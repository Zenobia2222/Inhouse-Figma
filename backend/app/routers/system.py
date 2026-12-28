"""Expose health checks, runtime configuration, profiles, and metrics."""

from __future__ import annotations

import asyncio
import shutil

import httpx
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.config import settings
from app.database import get_db
from app.models import Project, ProjectVersion, Run
from app.profiles import list_experiment_profiles
from app.routers.serializers import as_utc
from app.routers.settings import effective_locked_model
from app.run_manager import run_manager
from app.schemas import (
    AsrTranscribeOut,
    OpsMetricsOut,
    ProfileOut,
    RuntimeConfigOut,
    UserInfo,
    UserOpsStat,
)
from app.visual_rsi import discover_chromium_executable

health_router = APIRouter()
router = APIRouter()


def _availability() -> dict[str, bool]:
    return {
        "codex_cli_available": bool(shutil.which("codex")),
        "chromium_available": bool(discover_chromium_executable()),
    }


@health_router.get("/api/health")
async def health():
    return {
        **await asyncio.to_thread(_availability),
        "status": "ok",
        "app": settings.app_name,
        "ldap_mode": settings.ldap_mode,
        "db_dialect": "postgresql" if "postgres" in settings.database_url else "sqlite_wal",
    }


@router.get("/api/config/runtime", response_model=RuntimeConfigOut)
async def get_runtime_config(
    _user: UserInfo = Depends(get_current_user),
):
    return RuntimeConfigOut(
        engine_type="codex_cli",
        **await asyncio.to_thread(_availability),
        locked_model=effective_locked_model(),
        task_timeout_sec=settings.run_timeout_seconds,
        max_concurrent_runs=settings.max_concurrent_runs,
        asr_configured=bool((settings.asr_base_url or "").strip()),
        require_byok=settings.require_byok,
    )


# ---------------------------------------------------------------------------
# M3: Experiment Profiles & CC Plugin Registry (A/B Blind Evaluation)
# ---------------------------------------------------------------------------
@router.get("/api/profiles", response_model=list[ProfileOut])
async def get_experiment_profiles(_user: UserInfo = Depends(get_current_user)):
    return [
        ProfileOut(
            id=p.id,
            name=p.name,
            tagline=p.tagline,
            theme_hint=p.theme_hint,
            has_plugin=bool(p.plugin_dir and p.plugin_dir.is_dir()),
        )
        for p in list_experiment_profiles()
    ]


# ---------------------------------------------------------------------------
# M4: Ops Metrics & Health Telemetry
# ---------------------------------------------------------------------------
@router.get("/api/ops/metrics", response_model=OpsMetricsOut)
async def get_ops_metrics(
    _user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    total_projects = int((await db.execute(select(func.count(Project.id)))).scalar_one())
    total_versions = int((await db.execute(select(func.count(ProjectVersion.id)))).scalar_one())
    runs_all = (await db.execute(select(Run))).scalars().all()
    total_runs = len(runs_all)
    success_total = sum(1 for r in runs_all if r.status == "success")
    overall_rate = round((success_total / total_runs) * 100, 1) if total_runs else 100.0

    by_user: dict[str, list[Run]] = {}
    for r in runs_all:
        by_user.setdefault(r.user_ldap, []).append(r)

    per_user_stats: list[UserOpsStat] = []
    for uid, u_runs in sorted(by_user.items()):
        u_total = len(u_runs)
        u_ok = sum(1 for r in u_runs if r.status == "success")
        u_fail = sum(1 for r in u_runs if r.status in ("failed", "timeout"))
        durations = [
            max(0.0, (as_utc(r.finished_at) - as_utc(r.created_at)).total_seconds())  # type: ignore[operator]
            for r in u_runs
            if r.finished_at and r.created_at
        ]
        avg_dur = round(sum(durations) / len(durations), 1) if durations else 0.0
        per_user_stats.append(
            UserOpsStat(
                user_ldap=uid,
                total_runs=u_total,
                success_runs=u_ok,
                failed_runs=u_fail,
                success_rate=round((u_ok / u_total) * 100, 1) if u_total else 100.0,
                avg_duration_sec=avg_dur,
            )
        )

    return OpsMetricsOut(
        active_slots=run_manager.active_slot_count,
        max_concurrent_runs=settings.max_concurrent_runs,
        total_projects=total_projects,
        total_versions=total_versions,
        total_runs=total_runs,
        success_rate=overall_rate,
        engine_type="codex_cli",
        **await asyncio.to_thread(_availability),
        locked_model=effective_locked_model(),
        claude_cli_available=bool(shutil.which("claude")),
        loaded_profiles=len(list_experiment_profiles()),
        per_user=per_user_stats,
    )


# ---------------------------------------------------------------------------
# US-10 (V2): Intranet ASR Voice-to-Text Proxy (In-Memory 16kHz WAV, No Disk)
# ---------------------------------------------------------------------------
@router.post("/api/asr/transcribe", response_model=AsrTranscribeOut)
async def transcribe_voice(
    audio: UploadFile = File(...),
    _user: UserInfo = Depends(get_current_user),
):
    raw = await audio.read()
    if not raw:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="音频内容为空")
    if len(raw) > 10 * 1024 * 1024:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="AUDIO_TOO_LARGE: 单次语音文件不能超过 10MB（约 60 秒）",
        )

    asr_base = (settings.asr_base_url or "").strip().rstrip("/")
    if not asr_base:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ASR_UNAVAILABLE: 内网语音转写服务尚未配置（ASR_BASE_URL），请先改用文字输入。",
        )

    url = f"{asr_base}/v1/audio/transcriptions"
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=8.0)) as client:
            resp = await client.post(
                url,
                data={"model": settings.asr_model},
                files={"file": (audio.filename or "voice.wav", raw, audio.content_type or "audio/wav")},
            )
        if resp.status_code >= 400:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"ASR_UNAVAILABLE: 语音转写服务暂不可用（HTTP {resp.status_code}），请改用文字输入。",
            )
        data = resp.json()
        text_out = str(data.get("text") or "").strip()
        return AsrTranscribeOut(text=text_out)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ASR_UNAVAILABLE: 无法连接内网语音识别服务，请改用文字输入。",
        )
