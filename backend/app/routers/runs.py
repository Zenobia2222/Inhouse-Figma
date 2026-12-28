"""Start, inspect, and stream generation runs."""

from __future__ import annotations

import json
from typing import Optional

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    status,
)
from fastapi.responses import PlainTextResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sse_starlette.sse import EventSourceResponse

from app.auth import get_current_user
from app.database import async_session_factory, get_db
from app.models import (
    DesignAssetVersion,
    Project,
    ProjectPage,
    Run,
)
from app.routers.deps import require_owned_page
from app.routers.serializers import (
    serialize_run,
)
from app.run_manager import run_manager
from app.sanitizer import sanitize_text
from app.schemas import (
    RunCreate,
    RunOut,
    RunRetryRequest,
    StandardTraceEvent,
    UserInfo,
)

project_list_router = APIRouter()
create_router = APIRouter()
router = APIRouter()
page_router = APIRouter()


async def _batch_latest_design_version_map(db: AsyncSession, runs: list[Run]) -> dict[str, int]:
    """Single grouped query to backfill read-only `latest_version_num` on run snapshots (zero N+1)."""
    asset_ids: set[str] = set()
    for r in runs:
        try:
            snaps = json.loads(r.element_snapshots_json or "[]")
        except Exception:
            continue
        if isinstance(snaps, list):
            for s in snaps:
                if isinstance(s, dict) and s.get("design_asset_id"):
                    asset_ids.add(str(s["design_asset_id"]))
    if not asset_ids:
        return {}
    rows = (
        await db.execute(
            select(DesignAssetVersion.asset_id, func.max(DesignAssetVersion.version_num))
            .where(
                DesignAssetVersion.asset_id.in_(list(asset_ids)),
                DesignAssetVersion.is_deleted == False,  # noqa: E712
            )
            .group_by(DesignAssetVersion.asset_id)
        )
    ).all()
    return {aid: int(mx or 0) for aid, mx in rows}


@project_list_router.get("/api/projects/{project_id}/runs", response_model=list[RunOut])
async def list_project_runs(
    project_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj = await db.get(Project, project_id)
    if not proj or proj.owner_ldap != user.ldap_username:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="项目不存在或无访问权限")

    res = await db.execute(
        select(Run)
        .options(selectinload(Run.events))
        .where(Run.project_id == project_id)
        .order_by(Run.created_at.asc())
    )
    run_rows = list(res.scalars().all())
    latest_map = await _batch_latest_design_version_map(db, run_rows)
    return [serialize_run(r, latest_map) for r in run_rows]


@create_router.post("/api/projects/{project_id}/runs", response_model=RunOut, status_code=status.HTTP_202_ACCEPTED)
async def create_run(
    project_id: str,
    body: RunCreate,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    merged_private_assets: list[dict] = (
        [item.model_dump() for item in body.private_assets] if body.private_assets else []
    )
    run = await run_manager.start_run(
        db=db,
        user_ldap=user.ldap_username,
        project_id=project_id,
        prompt=body.prompt,
        element_ids=body.element_ids,
        shared_placements=[p.model_dump() for p in body.shared_placements],
        mode=body.mode,
        viewport_width=body.viewport_width,
        viewport_height=body.viewport_height,
        base_version=body.base_version,
        auto_match_elements=body.auto_match_elements,
        profile_id=body.profile_id,
        private_assets=merged_private_assets or None,
        reference_image_hash=body.reference_image_hash,
        reference_image_hashes=body.reference_image_hashes or None,
        reference_designs=[rd.model_dump() for rd in body.reference_designs] or None,
        source_page_ids=body.source_page_ids,
        target_components=[item.model_dump() for item in body.target_components] if body.target_components else None,
        mastergo_bundle_id=body.mastergo_bundle_id,
    )
    res = await db.execute(select(Run).options(selectinload(Run.events)).where(Run.id == run.id))
    return serialize_run(res.scalar_one())


@create_router.post("/api/runs/{run_id}/retry", response_model=RunOut, status_code=status.HTTP_202_ACCEPTED)
async def retry_run(
    run_id: str,
    body: Optional[RunRetryRequest] = None,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Retry a previous run (or re-run excluding unwanted auto-matched elements) on its original base_version."""
    orig = await db.get(Run, run_id)
    if not orig or orig.user_ldap != user.ldap_username:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="任务不存在或无权重试")
    retry_page = await db.get(ProjectPage, orig.page_id) if orig.page_id else None
    orig_mg_bundle_id = getattr(orig, "mastergo_bundle_id", None)
    if orig_mg_bundle_id:
        if retry_page and retry_page.current_version > 0:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="该页面已成功生成 V1，不允许重新执行首次 MasterGo 生成任务。",
            )
        new_run = await run_manager.start_run(
            db=db,
            user_ldap=user.ldap_username,
            project_id=orig.project_id,
            prompt=orig.prompt,
            element_ids=[],
            mode="create",
            page_id=orig.page_id,
            base_version=0,
            auto_match_elements=False,
            mastergo_bundle_id=orig_mg_bundle_id,
        )
        res = await db.execute(select(Run).options(selectinload(Run.events)).where(Run.id == new_run.id))
        return serialize_run(res.scalar_one())

    try:
        orig_ids = json.loads(orig.element_ids or "[]")
    except Exception:
        orig_ids = []

    original_snapshots: list[dict] = []
    try:
        raw_snapshots = json.loads(orig.element_snapshots_json or "[]")
        if isinstance(raw_snapshots, list):
            original_snapshots = [item for item in raw_snapshots if isinstance(item, dict)]
    except Exception:
        original_snapshots = []

    try:
        original_source_page_ids = json.loads(getattr(orig, "source_page_ids_json", "[]") or "[]")
        if not isinstance(original_source_page_ids, list):
            original_source_page_ids = []
    except Exception:
        original_source_page_ids = []

    excluded = set(body.exclude_element_ids) if body and body.exclude_element_ids else set()
    kept_ids = [eid for eid in orig_ids if eid not in excluded]
    shared_placements = []
    private_assets = []
    target_components = []
    reference_designs_retry: list[dict] = []
    viewport_width = getattr(orig, "viewport_width", None) or 0
    viewport_height = getattr(orig, "viewport_height", None) or 0
    snap_vp_w = 0
    snap_vp_h = 0
    for item in original_snapshots:
        source = item.get("source")
        element_id = str(item.get("element_id") or "")
        if element_id in excluded:
            continue
        if source == "shared" and item.get("instance_id") and item.get("bbox_rel"):
            shared_placements.append({
                key: item[key] for key in ("element_id", "instance_id", "bbox_rel", "element_kind",
                                            "appearance_desc", "effect_desc", "interaction_desc") if item.get(key) is not None
            })
        elif source == "private_crop" and item.get("image_hash"):
            private_assets.append(
                {
                    "crop_hash": item["image_hash"],
                    "name": item.get("name") or "拆解图元",
                    "category": item.get("category") or "设计稿拆解",
                    "appearance_desc": item.get("appearance_desc") or "",
                    "effect_desc": item.get("effect_desc") or "",
                    "interaction_desc": item.get("interaction_desc") or "",
                    "base_width": item.get("base_width"),
                    "base_height": item.get("base_height"),
                    "bbox_rel": item.get("bbox_rel"),
                    "element_kind": item.get("element_kind"),
                }
            )
        elif source == "reference_design" and item.get("image_hash"):
            if not snap_vp_w and item.get("viewport_width"):
                snap_vp_w = int(item["viewport_width"])
            if not snap_vp_h and item.get("viewport_height"):
                snap_vp_h = int(item["viewport_height"])
            dvid = item.get("design_version_id")
            reference_designs_retry.append(
                {
                    "source": "library" if dvid else "temp",
                    "image_hash": str(item["image_hash"]).strip().lower(),
                    "design_version_id": dvid,
                    "name": item.get("design_name") or item.get("name"),
                }
            )
        elif source == "canvas_target":
            target_components.append(
                {
                    "pf_id": element_id.removeprefix("target_"),
                    "component_name": item.get("name") or element_id,
                    "tag": item.get("category") or "画布对象",
                    "text_preview": item.get("description") or "",
                    "width": item.get("base_width"),
                    "height": item.get("base_height"),
                    "x": item.get("x"),
                    "y": item.get("y"),
                }
            )
    # Earlier migrations populated missing viewports with the default pair.
    if (viewport_width, viewport_height) == (1920, 1200) and snap_vp_w and snap_vp_h:
        viewport_width, viewport_height = snap_vp_w, snap_vp_h
    viewport_width = viewport_width or snap_vp_w or 1920
    viewport_height = viewport_height or snap_vp_h or 1200

    retry_mode = getattr(orig, "mode", "auto")
    if retry_mode == "auto":
        retry_mode = "create" if orig.baseline_version == 0 else "revise"
        legacy_v1_redesign_prompt = "本轮（V1）" in orig.prompt or "本轮(V1)" in orig.prompt
        if orig.baseline_version == 1 and retry_page and retry_page.current_version == 1 and legacy_v1_redesign_prompt:
            retry_mode = "redesign"

    new_run = await run_manager.start_run(
        db=db,
        user_ldap=user.ldap_username,
        project_id=orig.project_id,
        prompt=orig.prompt,
        element_ids=kept_ids,
        shared_placements=shared_placements,
        viewport_width=viewport_width,
        viewport_height=viewport_height,
        mode=retry_mode if retry_mode in {"auto", "create", "revise", "redesign"} else "auto",
        page_id=orig.page_id,
        base_version=orig.baseline_version,
        auto_match_elements=False,
        private_assets=private_assets,
        reference_designs=reference_designs_retry or None,
        allow_deleted_design_versions=True,
        target_components=target_components,
        source_page_ids=original_source_page_ids,
    )
    res = await db.execute(select(Run).options(selectinload(Run.events)).where(Run.id == new_run.id))
    return serialize_run(res.scalar_one())


@router.post("/api/runs/{run_id}/cancel")
async def cancel_run(
    run_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    cancelled = await run_manager.cancel_run(db, user.ldap_username, run_id)
    return {"ok": True, "cancelled": cancelled}


@router.get("/api/runs/{run_id}/stream")
async def stream_run(
    run_id: str,
    afterSeq: int = Query(default=0, ge=0),
    user: UserInfo = Depends(get_current_user),
):
    async with async_session_factory() as db:
        run = await db.get(Run, run_id)
        if not run or run.user_ldap != user.ldap_username:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="任务不存在或无权限订阅")

    return EventSourceResponse(
        run_manager.stream_events(run_id, after_seq=afterSeq),
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/api/runs/{run_id}/error-report")
async def export_sanitized_error_report(
    run_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(select(Run).options(selectinload(Run.events)).where(Run.id == run_id))
    run = res.scalar_one_or_none()
    if not run or run.user_ldap != user.ldap_username:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="任务不存在或无访问权限")

    lines = [
        "=== AI 交互原型工作台 · 脱敏错误诊断报告 ===",
        f"Run ID       : {run.id}",
        f"Project ID   : {run.project_id}",
        f"Status       : {run.status}",
        f"Baseline Ver : V{run.baseline_version}",
        f"Created At   : {run.created_at.isoformat()}",
        f"Finished At  : {run.finished_at.isoformat() if run.finished_at else 'N/A'}",
        "",
        "--- 脱敏原因摘要 ---",
        sanitize_text(run.error_message_safe or "(无错误信息)", 2000),
        "",
        "--- 脱敏技术细节 ---",
        sanitize_text(run.error_detail_safe or "(无详细堆栈)", 3000),
        "",
        "--- 脱敏 Trace 事件流 ---",
    ]
    for ev_row in sorted(run.events, key=lambda x: x.seq):
        try:
            ev = StandardTraceEvent.model_validate_json(ev_row.payload_json)
            lines.append(f"[#{ev.seq:02d}] ({ev.card_type}/{ev.status}, {ev.duration_ms}ms) {ev.title}")
            if ev.detail:
                lines.append(f"      {sanitize_text(ev.detail, 500)}")
        except Exception:
            continue

    report_text = "\n".join(lines)
    return PlainTextResponse(
        content=report_text,
        headers={
            "Content-Disposition": f'attachment; filename="error_report_{run.id}.txt"',
        },
    )


@page_router.get("/api/pages/{page_id}/runs", response_model=list[RunOut])
async def list_page_runs(
    page_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, pg = await require_owned_page(db, page_id, user)
    res = await db.execute(
        select(Run)
        .options(selectinload(Run.events))
        .where(Run.page_id == pg.id)
        .order_by(Run.created_at.asc())
    )
    run_rows = list(res.scalars().all())
    latest_map = await _batch_latest_design_version_map(db, run_rows)
    return [serialize_run(r, latest_map) for r in run_rows]


@page_router.post("/api/pages/{page_id}/runs", response_model=RunOut, status_code=status.HTTP_202_ACCEPTED)
async def create_page_run(
    page_id: str,
    body: RunCreate,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj, pg = await require_owned_page(db, page_id, user)
    run = await run_manager.start_run(
        db=db,
        user_ldap=user.ldap_username,
        project_id=proj.id,
        page_id=pg.id,
        prompt=body.prompt,
        element_ids=body.element_ids,
        shared_placements=[p.model_dump() for p in body.shared_placements],
        mode=body.mode,
        viewport_width=body.viewport_width,
        viewport_height=body.viewport_height,
        base_version=body.base_version,
        auto_match_elements=body.auto_match_elements,
        profile_id=body.profile_id,
        private_assets=[pa.model_dump() for pa in body.private_assets],
        reference_image_hash=body.reference_image_hash,
        reference_image_hashes=body.reference_image_hashes,
        reference_designs=[rd.model_dump() for rd in body.reference_designs] or None,
        source_page_ids=body.source_page_ids,
        target_components=[tc.model_dump() for tc in body.target_components],
        mastergo_bundle_id=body.mastergo_bundle_id,
    )
    res = await db.execute(
        select(Run).options(selectinload(Run.events)).where(Run.id == run.id)
    )
    return serialize_run(res.scalar_one())
