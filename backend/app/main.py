from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import mimetypes
import os
import re
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Optional
from urllib.parse import quote

# Ensure strict ES module MIME types work reliably on Windows registries & minimal Linux images
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("application/javascript", ".mjs")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("application/wasm", ".wasm")

import httpx
from fastapi import Depends, FastAPI, File, HTTPException, Path as ApiPath, Query, Request, Response, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sse_starlette.sse import EventSourceResponse

from app.auth import (
    authenticate_ldap,
    clear_session_cookie,
    create_session_token,
    get_current_user,
    set_session_cookie,
)
from app.config import settings
from app.commit_suggester import suggest_for_html_import, suggest_for_visual_patch
from app.interaction_doc import OrganizeRequirements, RequirementSection, organize_requirements
from app.crypto import decrypt_api_key, encrypt_api_key, mask_api_key
from app.logging_setup import request_id_var, setup_logging, shutdown_logging
from app.database import async_session_factory, get_db, init_db
from app.deconstruct import (
    DEFAULT_DC_GUIDANCE_PROMPT,
    _DC_CONTRACT_PROMPT,
    crop_design_regions,
    extract_components_via_vision,
    normalize_design_image,
)
from app.runners.cc_cli import _GEN_SECURITY_CONTRACT, _default_gen_rules_prompt
from app.runners.codex_cli import CODEX_FROZEN_PROMPT_CONTRACT
from app.harness import HarnessSettings, clean_gateway_url, merge_harness, parse_harness, resolve_deconstruct
from app.llm_probe import list_gateway_models, ping_model
from app.models import DesignAssetVersion, MasterGoBundle, Project, ProjectDesign, ProjectPage, ProjectVersion, Run, SharedElement, SfsRun, UserSetting, utcnow
from app.mastergo_mcp import MasterGoError, MasterGoMCPClient, MasterGoUrlError, parse_mastergo_url
from app.mastergo_pipeline import (
    cleanup_expired_and_finished_bundles,
    mastergo_import_manager,
    serialize_bundle_out,
)
from app import design_library_routes, html_routes
from app.sfs_manager import (
    sfs_manager,
    SFS_DEFAULT_RULES_PROMPT,
    SFS_FROZEN_CONTRACT,
    read_skill_markdown,
    write_skill_markdown,
    get_skill_meta,
    _SKILL_PATHS,
)
from app.profiles import list_experiment_profiles
from app.run_manager import run_manager
from app.visual_editor import (
    VisualPatchRequest,
    apply_visual_patches,
    build_visual_overrides_script,
    ensure_visual_overrides_script_tag,
    inject_pf_ids,
)
from app.sanitizer import sanitize_text
from app.schemas import (
    AsrTranscribeOut,
    AttachedElementSnapshot,
    CommitMessageUpdate,
    CroppedAssetOut,
    DeconstructCropOut,
    DeconstructCropRequest,
    DeconstructExtractOut,
    DeconstructExtractRequest,
    DeconstructFinalizeKindsRequest,
    DeconstructImageOut,
    DeconstructItemOut,
    DeconstructPromoteRequest,
    ElementCreate,
    ElementOut,
    ElementUpdate,
    ElementUploadOut,
    ImportHtmlOut,
    ImportHtmlRequest,
    LoginRequest,
    MasterGoBundleOut,
    MasterGoImportRequest,
    MasterGoLayerItem,
    MasterGoPagesOut,
    MasterGoPagesRequest,
    ModelProbeOut,
    ModelProbeRequest,
    OpsMetricsOut,
    PageCreate,
    PageOut,
    PageRename,
    ProfileOut,
    ProjectCreate,
    ProjectDesignOut,
    ProjectDesignRename,
    ProjectOut,
    ProjectRename,
    DeletePageVersionOut,
    ProjectVersionOut,
    RunCreate,
    RunOut,
    RunRetryRequest,
    RuntimeConfigOut,
    SfsRunCreate,
    SfsRunOut,
    SetBaselineRequest,
    StandardTraceEvent,
    UserApiKeyOut,
    UserApiKeyUpdate,
    UserInfo,
    UserOpsStat,
)
from app.seed_elements import seed_preset_elements
from app.storage import (
    normalize_design_png,
    atomic_write_bytes,
    atomic_write_text,
    commit_html_to_nas_version,
    copy_nas_version_src,
    delete_page_storage,
    delete_project_storage,
    slugify_page_name,
    get_nas_deconstruct_asset_path,
    get_nas_element_image_path,
    get_nas_element_image_variant_path,
    get_nas_element_svg_path,
    get_nas_version_src_dir,
    get_project_workdir,
    read_nas_version_html,
    resolve_project_asset_image_path,
    resolve_reference_design_path,
    restore_workdir_from_version,
    save_immutable_element_image,
    sync_baseline_to_workdir,
)
from app.validator import build_offline_export_package, build_preview_html, bundle_local_workspace_html, validate_html_artifact


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await init_db()
    await run_manager.recover_orphaned_runs()
    await sfs_manager.recover_orphaned_runs()
    try:
        await cleanup_expired_and_finished_bundles()
    except Exception:
        logger.exception("Failed to run startup MasterGo bundle cleanup")
    async with async_session_factory() as db:
        await seed_preset_elements(db)
        # Seed encrypted BYOK key for demo user (e.g. zhangsan) on first boot if configured,
        # while other users (lisi/wangwu) remain unconfigured for AC-21 testing.
        seed_user = (settings.seed_demo_byok_user or "").strip()
        if seed_user and settings.llm_api_key:
            existing_key = await db.get(UserSetting, seed_user)
            if not existing_key:
                db.add(
                    UserSetting(
                        user_ldap=seed_user,
                        api_key_encrypted=encrypt_api_key(settings.llm_api_key),
                        api_key_masked=mask_api_key(settings.llm_api_key),
                    )
                )
                await db.commit()
    try:
        yield
    finally:
        shutdown_logging()


setup_logging(settings.log_level, settings.log_file, settings.log_retention_days)
logger = logging.getLogger("app.main")

app = FastAPI(
    title="AI 交互原型工作台 API",
    version="1.0.0",
    lifespan=lifespan,
)
app.include_router(html_routes.router, prefix="/api/projects/{project_id}")
app.include_router(html_routes.router, prefix="/api/pages/{page_id}")
app.include_router(design_library_routes.router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

_REQ_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


@app.middleware("http")
async def request_tracing_middleware(request: Request, call_next):
    raw_req_id = (request.headers.get("x-request-id") or "").strip()
    req_id = raw_req_id if _REQ_ID_RE.match(raw_req_id) else uuid.uuid4().hex[:8]
    token = request_id_var.set(req_id)
    start = time.perf_counter()
    method = request.method
    path = request.url.path
    try:
        response = await call_next(request)
    except Exception:
        duration_ms = (time.perf_counter() - start) * 1000.0
        logger.exception("%s %s -> 500 (%.0fms)", method, path, duration_ms)
        raise
    else:
        duration_ms = (time.perf_counter() - start) * 1000.0
        response.headers["X-Request-ID"] = req_id
        status_code = response.status_code
        is_quiet_path = (
            path == "/api/health"
            or path.startswith("/assets/")
            or (method == "GET" and path.startswith("/api/elements/assets/"))
            or (method == "GET" and path.startswith("/api/design-library/assets/"))
        )
        if status_code >= 500:
            logger.error("%s %s -> %d (%.0fms)", method, path, status_code, duration_ms)
        elif status_code >= 400:
            logger.warning("%s %s -> %d (%.0fms)", method, path, status_code, duration_ms)
        elif is_quiet_path:
            logger.debug("%s %s -> %d (%.0fms)", method, path, status_code, duration_ms)
        else:
            logger.info("%s %s -> %d (%.0fms)", method, path, status_code, duration_ms)
        return response
    finally:
        request_id_var.reset(token)


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _serialize_page(pg: ProjectPage) -> PageOut:
    return PageOut(
        id=pg.id,
        project_id=pg.project_id,
        name=pg.name,
        slug=pg.slug,
        page_type="flow" if pg.page_type == "flow" else "screen",
        sort_order=pg.sort_order,
        session_id=pg.session_id,
        current_version=pg.current_version,
        baseline_version=pg.baseline_version,
        pending_revert_note=pg.pending_revert_note,
        is_running=pg.is_running,
        active_run_id=pg.active_run_id,
        created_at=_as_utc(pg.created_at) or pg.created_at,
        updated_at=_as_utc(pg.updated_at) or pg.updated_at,
    )


def _serialize_project(p: Project, pages: Optional[list[ProjectPage]] = None) -> ProjectOut:
    page_outs = [_serialize_page(pg) for pg in (pages or [])]
    return ProjectOut(
        id=p.id,
        owner_ldap=p.owner_ldap,
        name=p.name,
        session_id=p.session_id,
        current_version=p.current_version,
        baseline_version=p.baseline_version,
        pending_revert_note=p.pending_revert_note,
        is_running=p.is_running,
        active_run_id=p.active_run_id,
        pages=page_outs,
        created_at=_as_utc(p.created_at) or p.created_at,
        updated_at=_as_utc(p.updated_at) or p.updated_at,
    )


async def _ensure_project_pages(db: AsyncSession, proj: Project) -> list[ProjectPage]:
    res = await db.execute(
        select(ProjectPage)
        .where(ProjectPage.project_id == proj.id)
        .order_by(ProjectPage.sort_order.asc(), ProjectPage.created_at.asc())
    )
    pages = list(res.scalars().all())
    screen_pages = [pg for pg in pages if pg.page_type == "screen"]
    flow_pages = [pg for pg in pages if pg.page_type == "flow"]
    changed = False
    if not screen_pages:
        default_screen = ProjectPage(
            project_id=proj.id,
            name="页面 1",
            slug="page_1",
            page_type="screen",
            sort_order=0,
            session_id=proj.session_id,
            current_version=proj.current_version,
            baseline_version=proj.baseline_version,
            pending_revert_note=proj.pending_revert_note,
        )
        db.add(default_screen)
        pages.insert(0, default_screen)
        changed = True
    if not flow_pages:
        flow_page = ProjectPage(
            project_id=proj.id,
            name="联调原型",
            slug="flow",
            page_type="flow",
            sort_order=9999,
        )
        db.add(flow_page)
        pages.append(flow_page)
        changed = True
    if changed:
        await db.commit()
        res = await db.execute(
            select(ProjectPage)
            .where(ProjectPage.project_id == proj.id)
            .order_by(ProjectPage.sort_order.asc(), ProjectPage.created_at.asc())
        )
        pages = list(res.scalars().all())
    return pages


async def _get_default_screen_page(db: AsyncSession, proj: Project) -> ProjectPage:
    pages = await _ensure_project_pages(db, proj)
    for pg in pages:
        if pg.page_type == "screen":
            return pg
    return pages[0]


async def _require_owned_page(
    db: AsyncSession, page_id: str, user: UserInfo
) -> tuple[Project, ProjectPage]:
    pg = await db.get(ProjectPage, page_id)
    if not pg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="页面不存在")
    proj = await db.get(Project, pg.project_id)
    if not proj or proj.owner_ldap != user.ldap_username:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="页面不存在或无访问权限")
    return proj, pg


def _serialize_element(e: SharedElement, current_user_ldap: str) -> ElementOut:
    file_ext = "svg" if Path(e.nas_image_path or "").suffix.lower() == ".svg" else "png"
    return ElementOut(
        id=e.id,
        name=e.name,
        category=e.category,
        purpose=getattr(e, "purpose", "") or e.description,
        behavior=getattr(e, "behavior", "") or "",
        appearance_desc=getattr(e, "appearance_desc", None),
        effect_desc=getattr(e, "effect_desc", None),
        interaction_desc=getattr(e, "interaction_desc", None),
        base_width=getattr(e, "base_width", None),
        base_height=getattr(e, "base_height", None),
        element_kind=getattr(e, "element_kind", None),
        description=e.description,
        image_hash=e.image_hash,
        image_url=f"/api/elements/assets/{e.image_hash}.{file_ext}",
        file_ext=file_ext,
        creator_ldap=e.creator_ldap,
        can_edit=(e.creator_ldap == current_user_ldap),
        version=e.version,
        is_preset=e.is_preset,
        created_at=_as_utc(e.created_at) or e.created_at,
        updated_at=_as_utc(e.updated_at) or e.updated_at,
    )


def _serialize_version(v: ProjectVersion, hashes: Optional[list[str]] = None) -> ProjectVersionOut:
    if hashes is None:
        try:
            parsed = json.loads(v.referenced_hashes or "[]")
            hashes = parsed if isinstance(parsed, list) else []
        except Exception:
            hashes = []
    return ProjectVersionOut(
        id=v.id,
        project_id=v.project_id,
        page_id=v.page_id,
        version_num=v.version_num,
        parent_version=getattr(v, "parent_version", 0),
        referenced_hashes=hashes,
        run_id=v.run_id,
        prompt_summary=v.prompt_summary,
        commit_message=getattr(v, "commit_message", "") or "",
        suggested_commit_message=getattr(v, "suggested_commit_message", "") or "",
        has_external_assets=len(hashes) > 0,
        created_at=_as_utc(v.created_at) or v.created_at,
    )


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


def _serialize_run(r: Run, latest_version_map: Optional[dict[str, int]] = None) -> RunOut:
    try:
        elem_ids = json.loads(r.element_ids or "[]")
    except Exception:
        elem_ids = []
    try:
        snapshots_raw = json.loads(r.element_snapshots_json or "[]")
    except Exception:
        snapshots_raw = []
    attached: list[AttachedElementSnapshot] = []
    if isinstance(snapshots_raw, list):
        for item in snapshots_raw:
            try:
                if latest_version_map and isinstance(item, dict) and item.get("design_asset_id"):
                    item = {**item, "latest_version_num": latest_version_map.get(str(item["design_asset_id"]))}
                attached.append(AttachedElementSnapshot(**item))
            except Exception:
                continue

    events: list[StandardTraceEvent] = []
    for ev_row in sorted(r.events, key=lambda x: x.seq):
        try:
            events.append(StandardTraceEvent.model_validate_json(ev_row.payload_json))
        except Exception:
            continue

    try:
        src_page_ids = json.loads(getattr(r, "source_page_ids_json", "[]") or "[]")
    except Exception:
        src_page_ids = []
    return RunOut(
        id=r.id,
        project_id=r.project_id,
        page_id=getattr(r, "page_id", None),
        user_ldap=r.user_ldap,
        prompt=r.prompt,
        mode=getattr(r, "mode", "auto"),
        element_ids=elem_ids,
        attached_elements=attached,
        source_page_ids=src_page_ids,
        mastergo_bundle_id=getattr(r, "mastergo_bundle_id", None),
        baseline_version=r.baseline_version,
        result_version=r.result_version,
        status=r.status,  # type: ignore[arg-type]
        error_code=getattr(r, "error_code", None),
        error_message_safe=r.error_message_safe,
        events=events,
        created_at=_as_utc(r.created_at) or r.created_at,
        finished_at=_as_utc(r.finished_at),
    )


def _serialize_sfs_run(r: SfsRun) -> SfsRunOut:
    try:
        facts = json.loads(r.facts_json or "null")
    except Exception:
        facts = None
    try:
        manifest = json.loads(r.manifest_json or "null")
    except Exception:
        manifest = None
    try:
        warnings = json.loads(r.warnings_json or "[]")
    except Exception:
        warnings = []
    events: list[StandardTraceEvent] = []
    for row in sorted(r.events, key=lambda x: x.seq):
        try:
            events.append(StandardTraceEvent.model_validate_json(row.payload_json))
        except Exception:
            continue
    return SfsRunOut(
        id=r.id,
        project_id=r.project_id,
        page_id=r.page_id,
        source=r.source,
        version_num=r.version_num,
        include_session=r.include_session,
        instruction=r.instruction,
        status=r.status,
        markdown=r.markdown,
        facts=facts,
        manifest=manifest,
        warnings=warnings,
        events=events,
        error_message_safe=r.error_message_safe,
        created_at=_as_utc(r.created_at) or r.created_at,
        finished_at=_as_utc(r.finished_at),
    )


@app.get("/api/health")
async def health():
    return {
        "status": "ok",
        "app": settings.app_name,
        "ldap_mode": settings.ldap_mode,
        "db_dialect": "postgresql" if "postgres" in settings.database_url else "sqlite_wal",
    }


# ---------------------------------------------------------------------------
# US-01: LDAP Auth
# ---------------------------------------------------------------------------
@app.post("/api/auth/login", response_model=UserInfo)
async def login(body: LoginRequest, response: Response):
    user = authenticate_ldap(body.username, body.password)
    token = create_session_token(user)
    set_session_cookie(response, token)
    return user


@app.post("/api/auth/logout")
async def logout(response: Response):
    clear_session_cookie(response)
    return {"ok": True}


@app.get("/api/auth/me", response_model=UserInfo)
async def get_me(user: UserInfo = Depends(get_current_user)):
    return user


# ---------------------------------------------------------------------------
# US-11: Per-User BYOK Encrypted API Key & Read-Only Runtime Config
# ---------------------------------------------------------------------------
def _effective_locked_model() -> str:
    return (settings.locked_model_id or "claude-sonnet-4-6").strip()


def _resolve_gateway(row: Optional[UserSetting]) -> str:
    return clean_gateway_url(row.gateway_base_url if row else None) or settings.llm_gateway_base_url


def _decrypt_main_key(row: Optional[UserSetting]) -> str:
    if row:
        try:
            return decrypt_api_key(row.api_key_encrypted)
        except ValueError:
            return ""
    return "" if settings.require_byok else (settings.llm_api_key or "")


def _user_settings_out(row: Optional[UserSetting]) -> UserApiKeyOut:
    harness = parse_harness(row.harness_json if row else None)
    eff_model = (row.preferred_model if row and row.preferred_model else None) or _effective_locked_model()
    eff_dc = (
        (row.deconstruct_model if row and row.deconstruct_model else None)
        or (settings.deconstruct_model_id or "").strip()
        or eff_model
    )
    engine_type = settings.protoforge_runner_engine
    is_codex = engine_type == "codex_cli"
    return UserApiKeyOut(
        configured=bool(row and row.api_key_encrypted),
        masked_key=(row.api_key_masked or None) if row else None,
        locked_model=eff_model,
        preferred_model=row.preferred_model if row else None,
        deconstruct_model=eff_dc,
        gateway_base_url=row.gateway_base_url if row else None,
        effective_gateway_base_url=_resolve_gateway(row),
        deconstruct_key_masked=row.deconstruct_api_key_masked if row else None,
        mastergo_token_configured=bool(row and row.mastergo_token_encrypted),
        mastergo_token_masked=row.mastergo_token_masked if row else None,
        harness=harness.model_dump(),
        harness_defaults=HarnessSettings().model_dump(),
        dc_default_guidance_prompt=DEFAULT_DC_GUIDANCE_PROMPT,
        dc_contract_prompt=_DC_CONTRACT_PROMPT,
        gen_default_rules_prompt="" if is_codex else _default_gen_rules_prompt(),
        gen_contract_prompt=CODEX_FROZEN_PROMPT_CONTRACT if is_codex else _GEN_SECURITY_CONTRACT,
        sfs_default_rules_prompt=SFS_DEFAULT_RULES_PROMPT,
        sfs_contract_prompt=SFS_FROZEN_CONTRACT,
        engine_type=engine_type,
        updated_at=_as_utc(row.updated_at) if row else None,
    )


@app.get("/api/user/api-key", response_model=UserApiKeyOut)
@app.get("/api/settings", response_model=UserApiKeyOut)
async def get_user_api_key(
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return _user_settings_out(await db.get(UserSetting, user.ldap_username))


@app.put("/api/user/api-key", response_model=UserApiKeyOut)
@app.put("/api/settings", response_model=UserApiKeyOut)
async def save_user_api_key(
    body: UserApiKeyUpdate,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Save per-user BYOK connection + model choices + MasterGo token + tunable harness."""
    row = await db.get(UserSetting, user.ldap_username)
    raw_key = (body.api_key or "").strip()
    has_mg_update = body.mastergo_token is not None or body.clear_mastergo_token
    if not row and not raw_key and not has_mg_update:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="首次保存请先输入您的个人 API Key")

    try:
        gw = clean_gateway_url(body.gateway_base_url) if body.gateway_base_url is not None else None
        new_harness_json: Optional[str] = None
        if body.harness is not None and not body.reset_harness:
            base = parse_harness(row.harness_json if row else None)
            new_harness_json = json.dumps(merge_harness(base, body.harness).model_dump(), ensure_ascii=False)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"配置校验失败：{sanitize_text(str(exc), 300)}")

    if not row:
        row = UserSetting(
            user_ldap=user.ldap_username,
            api_key_encrypted=encrypt_api_key(raw_key) if raw_key else "",
            api_key_masked=mask_api_key(raw_key) if raw_key else "",
        )
        db.add(row)
    elif raw_key:
        row.api_key_encrypted = encrypt_api_key(raw_key)
        row.api_key_masked = mask_api_key(raw_key)

    if body.preferred_model is not None:
        row.preferred_model = body.preferred_model.strip() or None
    if body.deconstruct_model is not None:
        row.deconstruct_model = body.deconstruct_model.strip() or None
    if gw is not None:
        row.gateway_base_url = gw or None
    if body.clear_deconstruct_key:
        row.deconstruct_api_key_encrypted = None
        row.deconstruct_api_key_masked = None
    elif body.deconstruct_api_key and body.deconstruct_api_key.strip():
        dk = body.deconstruct_api_key.strip()
        row.deconstruct_api_key_encrypted = encrypt_api_key(dk)
        row.deconstruct_api_key_masked = mask_api_key(dk)
    if body.clear_mastergo_token or (body.mastergo_token is not None and not body.mastergo_token.strip()):
        row.mastergo_token_encrypted = None
        row.mastergo_token_masked = None
    elif body.mastergo_token and body.mastergo_token.strip():
        mgt = body.mastergo_token.strip()
        row.mastergo_token_encrypted = encrypt_api_key(mgt)
        row.mastergo_token_masked = mask_api_key(mgt)
    if body.reset_harness:
        row.harness_json = None
    elif new_harness_json is not None:
        row.harness_json = new_harness_json
    row.updated_at = utcnow()
    await db.commit()
    await db.refresh(row)
    return _user_settings_out(row)


@app.post("/api/user/models/probe", response_model=ModelProbeOut)
async def probe_user_models(
    body: ModelProbeRequest,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List models exposed by the user's gateway (no `model`) or ping one model (with `model`)."""
    row = await db.get(UserSetting, user.ldap_username)
    harness = parse_harness(row.harness_json if row else None)
    main_key = _decrypt_main_key(row)
    if body.target == "deconstruct":
        _, key, gateway = resolve_deconstruct(row, harness, main_key)
    else:
        key, gateway = main_key, _resolve_gateway(row)
    if body.api_key and body.api_key.strip():
        key = body.api_key.strip()
    try:
        if body.gateway_base_url and body.gateway_base_url.strip():
            gateway = clean_gateway_url(body.gateway_base_url)
        if not key:
            return ModelProbeOut(ok=False, message="尚未配置 API Key，请先输入或保存")
        if body.model and body.model.strip():
            ok, latency, proto, msg = await ping_model(gateway, key, body.model.strip(), body.protocol)
            return ModelProbeOut(ok=ok, latency_ms=latency, protocol=proto, message=msg)
        models = await list_gateway_models(gateway, key)
        return ModelProbeOut(ok=True, models=models, message=f"网关 {gateway} 共 {len(models)} 个可用模型")
    except ValueError as exc:
        return ModelProbeOut(ok=False, message=str(exc))


@app.delete("/api/user/api-key")
async def delete_user_api_key(
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await db.get(UserSetting, user.ldap_username)
    if row:
        await db.delete(row)
        await db.commit()
    return {"ok": True}


@app.get("/api/config/runtime", response_model=RuntimeConfigOut)
async def get_runtime_config(
    _user: UserInfo = Depends(get_current_user),
):
    return RuntimeConfigOut(
        engine_type=settings.protoforge_runner_engine,
        locked_model=_effective_locked_model(),
        task_timeout_sec=settings.run_timeout_seconds,
        max_concurrent_runs=settings.max_concurrent_runs,
        asr_configured=bool((settings.asr_base_url or "").strip()),
        require_byok=settings.require_byok,
    )


# ---------------------------------------------------------------------------
# M3: Experiment Profiles & CC Plugin Registry (A/B Blind Evaluation)
# ---------------------------------------------------------------------------
@app.get("/api/profiles", response_model=list[ProfileOut])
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
@app.get("/api/ops/metrics", response_model=OpsMetricsOut)
async def get_ops_metrics(
    _user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    import shutil as _shutil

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
            max(0.0, (_as_utc(r.finished_at) - _as_utc(r.created_at)).total_seconds())  # type: ignore[operator]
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
        active_slots=run_manager._active_slots,
        max_concurrent_runs=settings.max_concurrent_runs,
        total_projects=total_projects,
        total_versions=total_versions,
        total_runs=total_runs,
        success_rate=overall_rate,
        engine_type=settings.protoforge_runner_engine,
        locked_model=_effective_locked_model(),
        claude_cli_available=bool(_shutil.which("claude")),
        loaded_profiles=len(list_experiment_profiles()),
        per_user=per_user_stats,
    )


# ---------------------------------------------------------------------------
# US-10 (V2): Intranet ASR Voice-to-Text Proxy (In-Memory 16kHz WAV, No Disk)
# ---------------------------------------------------------------------------
@app.post("/api/asr/transcribe", response_model=AsrTranscribeOut)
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


# ---------------------------------------------------------------------------
# US-02: Personal Workspace & Projects CRUD
# ---------------------------------------------------------------------------
@app.get("/api/projects", response_model=list[ProjectOut])
async def list_projects(
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        select(Project)
        .where(Project.owner_ldap == user.ldap_username)
        .order_by(Project.updated_at.desc())
    )
    projects = list(res.scalars().all())
    out: list[ProjectOut] = []
    for p in projects:
        pages = await _ensure_project_pages(db, p)
        out.append(_serialize_project(p, pages))
    return out


@app.post("/api/projects", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
async def create_project(
    body: ProjectCreate,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj = Project(
        owner_ldap=user.ldap_username,
        name=body.name.strip(),
        current_version=0,
        baseline_version=0,
        is_running=False,
    )
    db.add(proj)
    await db.commit()
    await db.refresh(proj)
    pages = await _ensure_project_pages(db, proj)
    # Initialize fixed local SSD workdirs immediately
    get_project_workdir(user.ldap_username, proj.id)
    for pg in pages:
        get_project_workdir(user.ldap_username, proj.id, page_id=pg.id)
    return _serialize_project(proj, pages)


@app.get("/api/projects/{project_id}", response_model=ProjectOut)
async def get_project(
    project_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj = await db.get(Project, project_id)
    if not proj or proj.owner_ldap != user.ldap_username:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="项目不存在或无访问权限")
    pages = await _ensure_project_pages(db, proj)
    return _serialize_project(proj, pages)


@app.patch("/api/projects/{project_id}", response_model=ProjectOut)
async def rename_project(
    project_id: str,
    body: ProjectRename,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj = await db.get(Project, project_id)
    if not proj or proj.owner_ldap != user.ldap_username:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="项目不存在或无访问权限")
    proj.name = body.name.strip()
    proj.updated_at = utcnow()
    await db.commit()
    await db.refresh(proj)
    pages = await _ensure_project_pages(db, proj)
    return _serialize_project(proj, pages)


# ---------------------------------------------------------------------------
# Phase 4 v2.0: Project Pages CRUD (1 Project -> N Screen Pages + 1 Flow Page)
# ---------------------------------------------------------------------------
@app.get("/api/projects/{project_id}/pages", response_model=list[PageOut])
async def list_project_pages(
    project_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj = await _require_owned_project(db, project_id, user)
    pages = await _ensure_project_pages(db, proj)
    return [_serialize_page(pg) for pg in pages]


@app.post("/api/projects/{project_id}/pages", response_model=PageOut, status_code=status.HTTP_201_CREATED)
async def create_project_page(
    project_id: str,
    body: PageCreate,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj = await _require_owned_project(db, project_id, user)
    pages = await _ensure_project_pages(db, proj)
    screen_pages = [pg for pg in pages if pg.page_type == "screen"]
    used_slugs = {pg.slug for pg in pages}
    next_order = max((pg.sort_order for pg in screen_pages), default=-1) + 1
    base_slug = slugify_page_name(body.name.strip(), fallback=f"page_{len(screen_pages) + 1}")
    slug = base_slug
    idx = 2
    while slug in used_slugs:
        slug = f"{base_slug}_{idx}"
        idx += 1

    new_pg = ProjectPage(
        project_id=proj.id,
        name=body.name.strip(),
        slug=slug,
        page_type="screen",
        sort_order=next_order,
    )
    db.add(new_pg)
    proj.updated_at = utcnow()
    await db.commit()
    await db.refresh(new_pg)
    get_project_workdir(user.ldap_username, proj.id, page_id=new_pg.id)
    return _serialize_page(new_pg)


@app.patch("/api/pages/{page_id}", response_model=PageOut)
async def rename_page(
    page_id: str,
    body: PageRename,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj, pg = await _require_owned_page(db, page_id, user)
    if pg.page_type == "flow":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="联调原型名称固定，不支持重命名")
    pg.name = body.name.strip()
    pg.updated_at = utcnow()
    proj.updated_at = utcnow()
    await db.commit()
    await db.refresh(pg)
    return _serialize_page(pg)


@app.delete("/api/pages/{page_id}")
async def delete_page(
    page_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj, pg = await _require_owned_page(db, page_id, user)
    if pg.page_type == "flow":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="联调原型不可删除")
    if pg.is_running:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="当前页面有 AI 任务运行中，无法删除")
    pages = await _ensure_project_pages(db, proj)
    screen_pages = [x for x in pages if x.page_type == "screen"]
    if len(screen_pages) <= 1:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="项目至少保留 1 个单页，无法删除最后一个页面")
    owner = proj.owner_ldap
    pid = proj.id
    pg_id = pg.id
    await db.delete(pg)
    proj.updated_at = utcnow()
    await db.commit()
    delete_page_storage(owner, pid, pg_id)
    return {"ok": True, "deleted_id": pg_id}


@app.delete("/api/projects/{project_id}")
async def delete_project(
    project_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj = await db.get(Project, project_id)
    if not proj or proj.owner_ldap != user.ldap_username:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="项目不存在或无访问权限")
    if proj.is_running:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="AI 任务运行中禁止删除该项目，请等待任务完成或先停止任务",
        )
    owner = proj.owner_ldap
    pid = proj.id
    await db.delete(proj)
    await db.commit()
    delete_project_storage(owner, pid)
    return {"ok": True}


# ---------------------------------------------------------------------------
# US-03: Shared Element Library CRUD + Immutable Hash Image Pool
# ---------------------------------------------------------------------------
@app.get("/api/elements", response_model=list[ElementOut])
async def list_elements(
    q: Optional[str] = Query(default=None),
    category: Optional[str] = Query(default=None),
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = (
        select(SharedElement)
        .where(SharedElement.is_deleted == False)  # noqa: E712
        .order_by(SharedElement.is_preset.desc(), SharedElement.updated_at.desc())
    )
    if category and category != "全部":
        stmt = stmt.where(SharedElement.category == category)
    res = await db.execute(stmt)
    items = res.scalars().all()
    if q and q.strip():
        kw = q.strip().lower()
        items = [
            e
            for e in items
            if kw in e.name.lower() or kw in e.description.lower() or kw in e.category.lower() or kw in e.creator_ldap.lower()
        ]
    return [_serialize_element(e, user.ldap_username) for e in items]


@app.post("/api/elements/upload", response_model=ElementUploadOut)
async def upload_element_image(
    file: UploadFile = File(...),
    _user: UserInfo = Depends(get_current_user),
):
    raw = await file.read()
    if len(raw) > 5 * 1024 * 1024:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="单张图元图片不能超过 5MB")
    try:
        img_hash, _, width, height, size_bytes = save_immutable_element_image(raw)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return ElementUploadOut(
        image_hash=img_hash,
        image_url=f"/api/elements/assets/{img_hash}.png",
        width=width,
        height=height,
        size_bytes=size_bytes,
    )


@app.get("/api/elements/assets/{image_hash}.png")
async def get_element_asset(
    image_hash: str,
    variant: Literal["original", "display", "thumb"] = Query(default="original"),
    _user: UserInfo = Depends(get_current_user),
):
    try:
        path = get_nas_element_image_variant_path(image_hash, variant=variant)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="非法的图元图片标识")
    if not path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="图元图片不存在")
    return FileResponse(
        path,
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=31536000, immutable"},
    )


@app.get("/api/elements/assets/{image_hash}.svg")
async def get_element_svg_asset(
    image_hash: str,
    _user: UserInfo = Depends(get_current_user),
):
    try:
        path = get_nas_element_svg_path(image_hash)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="非法的图元 SVG 标识")
    if not path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="图元 SVG 不存在")
    return FileResponse(
        path,
        media_type="image/svg+xml",
        headers={"Cache-Control": "public, max-age=31536000, immutable"},
    )


@app.post("/api/elements", response_model=ElementOut, status_code=status.HTTP_201_CREATED)
async def create_element(
    body: ElementCreate,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        img_path = get_nas_element_image_path(body.image_hash)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if not img_path.exists():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="请先上传图元示意图")

    purpose_txt = (body.purpose or "").strip()
    behavior_txt = (body.behavior or "").strip()
    desc_txt = (body.description or "").strip() or (
        f"{purpose_txt}；{behavior_txt}".strip("；") if (purpose_txt or behavior_txt) else body.name.strip()
    )
    if not purpose_txt:
        purpose_txt = desc_txt

    el = SharedElement(
        name=body.name.strip(),
        category=body.category.strip() or "通用控件",
        purpose=purpose_txt,
        behavior=behavior_txt,
        appearance_desc=(body.appearance_desc.strip() if body.appearance_desc is not None else None),
        effect_desc=(body.effect_desc.strip() if body.effect_desc is not None else None),
        interaction_desc=(body.interaction_desc.strip() if body.interaction_desc is not None else None),
        base_width=body.base_width,
        base_height=body.base_height,
        element_kind=body.element_kind,
        description=desc_txt,
        image_hash=body.image_hash,
        nas_image_path=str(img_path),
        creator_ldap=user.ldap_username,
        version=1,
        is_deleted=False,
        is_preset=False,
    )
    db.add(el)
    await db.commit()
    await db.refresh(el)
    return _serialize_element(el, user.ldap_username)


@app.post("/api/projects/{project_id}/deconstruct/finalize-kinds")
async def finalize_deconstruct_element_kinds(
    project_id: str,
    body: DeconstructFinalizeKindsRequest,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Record user's chosen `element_kind` for linked shared elements in the current project's
    deconstruct session:
    - If a shared element currently has `element_kind IS None`, finalize it once in DB.
    - If it already has a non-null `element_kind`, NEVER overwrite the shared library row;
      only persist the per-project override so the current page rebuild honors the user's choice.
    """
    await _require_owned_project(db, project_id, user)
    overrides: dict[str, str] = {}
    finalized_ids: list[str] = []
    if body.items:
        ids = [it.element_id for it in body.items]
        res = await db.execute(
            select(SharedElement).where(
                SharedElement.id.in_(ids),
                SharedElement.is_deleted == False,  # noqa: E712
            )
        )
        by_id = {e.id: e for e in res.scalars().all()}
        dirty = False
        for it in body.items:
            kind = "texture" if it.element_kind == "texture" else "control"
            overrides[it.element_id] = kind
            el = by_id.get(it.element_id)
            if el is not None and el.element_kind is None:
                el.element_kind = kind
                el.updated_at = utcnow()
                finalized_ids.append(el.id)
                dirty = True
        if dirty:
            await db.commit()

    # Persist per-project kind overrides alongside project-private deconstruct crops
    crops_dir = get_nas_deconstruct_asset_path(user.ldap_username, project_id, "crops", "0" * 64).parent
    override_path = crops_dir.parent / "kind_overrides.json"
    atomic_write_text(override_path, json.dumps(overrides, ensure_ascii=False))
    return {"ok": True, "finalized_ids": finalized_ids}


@app.put("/api/elements/{element_id}", response_model=ElementOut)
async def update_element(
    element_id: str,
    body: ElementUpdate,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    el = await db.get(SharedElement, element_id)
    if not el or el.is_deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="图元不存在")
    if el.creator_ldap != user.ldap_username:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="仅图元创建人可修改该图元")

    if body.name is not None:
        el.name = body.name.strip()
    if body.category is not None:
        el.category = body.category.strip() or el.category
    if body.purpose is not None:
        el.purpose = body.purpose.strip()
    if body.behavior is not None:
        el.behavior = body.behavior.strip()
    if body.appearance_desc is not None:
        el.appearance_desc = body.appearance_desc.strip()
    if body.effect_desc is not None:
        el.effect_desc = body.effect_desc.strip()
    if body.interaction_desc is not None:
        el.interaction_desc = body.interaction_desc.strip()
    if body.base_width is not None:
        el.base_width = body.base_width
    if body.base_height is not None:
        el.base_height = body.base_height
    if "element_kind" in body.model_fields_set:
        el.element_kind = body.element_kind
    if body.description is not None:
        el.description = body.description.strip()
    elif body.purpose is not None or body.behavior is not None:
        el.description = f"{el.purpose}；{el.behavior}".strip("；") or el.description
    if body.image_hash is not None and body.image_hash != el.image_hash:
        try:
            img_path = get_nas_element_image_path(body.image_hash)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
        if not img_path.exists():
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="上传的新图片不存在")
        el.image_hash = body.image_hash
        el.nas_image_path = str(img_path)

    el.version += 1
    el.updated_at = utcnow()
    await db.commit()
    await db.refresh(el)
    return _serialize_element(el, user.ldap_username)


@app.delete("/api/elements/{element_id}")
async def soft_delete_element(
    element_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    el = await db.get(SharedElement, element_id)
    if not el or el.is_deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="图元不存在")
    if el.creator_ldap != user.ldap_username:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="仅图元创建人可删除该图元")

    # Soft delete ONLY — never delete immutable NAS PNG so historical demos remain intact!
    el.is_deleted = True
    el.updated_at = utcnow()
    await db.commit()
    return {"ok": True}


# ---------------------------------------------------------------------------
# Phase 2.0: Design Draft Element Deconstruction (Minimal Set)
# ---------------------------------------------------------------------------
async def _require_owned_project(db: AsyncSession, project_id: str, user: UserInfo) -> Project:
    proj = await db.get(Project, project_id)
    if not proj or proj.owner_ldap != user.ldap_username:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="项目不存在或无访问权限")
    return proj


def _serialize_project_design(d: ProjectDesign) -> ProjectDesignOut:
    img_url = (
        f"/api/pages/{d.page_id}/designs/{d.id}/image"
        if getattr(d, "page_id", None)
        else f"/api/projects/{d.project_id}/designs/{d.id}/image"
    )
    return ProjectDesignOut(
        id=d.id,
        project_id=d.project_id,
        page_id=getattr(d, "page_id", None),
        name=d.name,
        image_hash=d.image_hash,
        width=d.width,
        height=d.height,
        sort_order=d.sort_order,
        image_url=img_url,
        created_at=_as_utc(d.created_at) or d.created_at,
    )


@app.get("/api/projects/{project_id}/designs", response_model=list[ProjectDesignOut])
async def list_project_designs(
    project_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_owned_project(db, project_id, user)
    res = await db.execute(
        select(ProjectDesign)
        .where(ProjectDesign.project_id == project_id)
        .order_by(ProjectDesign.sort_order.asc(), ProjectDesign.created_at.asc())
    )
    return [_serialize_project_design(d) for d in res.scalars().all()]


@app.post("/api/projects/{project_id}/designs", response_model=list[ProjectDesignOut], status_code=status.HTTP_201_CREATED)
async def upload_project_designs(
    project_id: str,
    files: list[UploadFile] = File(...),
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    project = await _require_owned_project(db, project_id, user)
    default_page = await _get_default_screen_page(db, project)
    if not files:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="请至少上传一张设计稿图片")
    if len(files) > 20:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="单次最多批量上传 20 张设计稿")

    max_order_res = await db.execute(
        select(func.coalesce(func.max(ProjectDesign.sort_order), 0)).where(
            ProjectDesign.project_id == project_id
        )
    )
    next_order = int(max_order_res.scalar_one())

    created: list[ProjectDesign] = []
    for f in files:
        raw = await f.read()
        if len(raw) > 5 * 1024 * 1024:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"设计稿「{f.filename or '未命名'}」超过 5MB 限制",
            )
        try:
            _, source_hash, png_bytes, width, height = normalize_design_image(raw)
            target = get_nas_deconstruct_asset_path(user.ldap_username, project_id, "sources", source_hash)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

        if not target.exists():
            atomic_write_bytes(target, png_bytes)

        next_order += 1
        stem = Path(f.filename or f"设计稿_{next_order}").stem.strip() or f"设计稿_{next_order}"
        row = ProjectDesign(
            project_id=project_id,
            page_id=default_page.id,
            name=stem[:120],
            image_hash=source_hash,
            width=width,
            height=height,
            sort_order=next_order,
        )
        db.add(row)
        created.append(row)

    await db.commit()
    for row in created:
        await db.refresh(row)
    return [_serialize_project_design(d) for d in created]


@app.get("/api/projects/{project_id}/designs/{design_id}/image")
async def get_project_design_image(
    project_id: str,
    design_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_owned_project(db, project_id, user)
    design = await db.get(ProjectDesign, design_id)
    if not design or design.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="设计稿不存在")
    path = get_nas_deconstruct_asset_path(user.ldap_username, project_id, "sources", design.image_hash)
    if not path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="设计稿原图文件缺失")
    return FileResponse(
        path,
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=31536000, immutable"},
    )


@app.patch("/api/projects/{project_id}/designs/{design_id}", response_model=ProjectDesignOut)
async def rename_project_design(
    project_id: str,
    design_id: str,
    body: ProjectDesignRename,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_owned_project(db, project_id, user)
    design = await db.get(ProjectDesign, design_id)
    if not design or design.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="设计稿不存在")
    design.name = body.name.strip()
    await db.commit()
    await db.refresh(design)
    return _serialize_project_design(design)


@app.delete("/api/projects/{project_id}/designs/{design_id}")
async def delete_project_design(
    project_id: str,
    design_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_owned_project(db, project_id, user)
    design = await db.get(ProjectDesign, design_id)
    if not design or design.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="设计稿不存在")
    await db.delete(design)
    await db.commit()
    return {"ok": True, "deleted_id": design_id}


@app.post("/api/projects/{project_id}/deconstruct/image", response_model=DeconstructImageOut)
async def upload_deconstruct_image(
    project_id: str,
    file: UploadFile = File(...),
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_owned_project(db, project_id, user)
    raw = await design_library_routes.read_design_upload(file)
    try:
        png_bytes, img = await asyncio.to_thread(normalize_design_png, raw, deconstruct=True)
        width, height = img.size
        raw_hash = hashlib.sha256(raw).hexdigest()
        source_hash = hashlib.sha256(png_bytes).hexdigest()
        target = get_nas_deconstruct_asset_path(user.ldap_username, project_id, "sources", source_hash)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    if not target.exists():
        atomic_write_bytes(target, png_bytes)

    # Idempotently sync uploaded design source into project_designs pool (deduped by image_hash)
    existing_des = await db.execute(
        select(ProjectDesign).where(
            ProjectDesign.project_id == project_id,
            ProjectDesign.image_hash == source_hash,
        )
    )
    if existing_des.scalar_one_or_none() is None:
        max_order_res = await db.execute(
            select(func.coalesce(func.max(ProjectDesign.sort_order), -1)).where(
                ProjectDesign.project_id == project_id
            )
        )
        next_order = int(max_order_res.scalar_one() or 0) + 1
        raw_name = Path(file.filename or "设计稿").stem.strip()[:120] or "设计稿"
        db.add(
            ProjectDesign(
                project_id=project_id,
                name=raw_name,
                image_hash=source_hash,
                width=width,
                height=height,
                sort_order=next_order,
            )
        )
        await db.commit()

    return DeconstructImageOut(
        raw_hash=raw_hash,
        source_hash=source_hash,
        width=width,
        height=height,
        image_url=f"/api/projects/{project_id}/deconstruct/assets/sources/{source_hash}.png",
        size_bytes=len(png_bytes),
    )


@app.get("/api/projects/{project_id}/deconstruct/assets/{kind}/{image_hash}.png")
async def get_deconstruct_asset(
    project_id: str,
    kind: Literal["sources", "crops"],
    image_hash: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_owned_project(db, project_id, user)
    try:
        path = get_nas_deconstruct_asset_path(user.ldap_username, project_id, kind, image_hash)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="非法的拆解图片标识")
    if not path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="拆解图片不存在")
    return FileResponse(
        path,
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=31536000, immutable"},
    )


@app.post("/api/projects/{project_id}/deconstruct/extract", response_model=DeconstructExtractOut)
async def extract_deconstruct_components(
    project_id: str,
    body: DeconstructExtractRequest,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_owned_project(db, project_id, user)
    try:
        source_path = resolve_reference_design_path(user.ldap_username, project_id, body.source_hash)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if not source_path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="设计稿原图不存在，请重新上传")

    logger.info(
        "deconstruct extract request user=%s project=%s source=%s",
        user.ldap_username, project_id, body.source_hash[:12],
    )

    # Resolve user BYOK key
    user_setting = await db.get(UserSetting, user.ldap_username)
    if user_setting:
        try:
            resolved_key = decrypt_api_key(user_setting.api_key_encrypted)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"API_KEY_REQUIRED: {exc}")
    elif settings.require_byok:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="API_KEY_REQUIRED: 请先在右上角配置您的个人 API Key 后再调用图元拆解",
        )
    else:
        resolved_key = settings.llm_api_key

    png_bytes = source_path.read_bytes()
    from PIL import Image as _PilImage
    with _PilImage.open(source_path) as im:
        width, height = im.size

    # F2.5: Query compact active shared elements catalog (<= 60) for single-call auto-match
    cat_res = await db.execute(
        select(SharedElement)
        .where(SharedElement.is_deleted == False)  # noqa: E712
        .order_by(SharedElement.is_preset.desc(), SharedElement.updated_at.desc())
        .limit(240)
    )
    catalog_elements = [
        {
            "id": el.id,
            "name": el.name,
            "category": el.category,
            "image_hash": el.image_hash,
            "element_kind": getattr(el, "element_kind", None),
            "appearance_desc": el.appearance_desc or el.purpose or el.description or "",
        }
        for el in cat_res.scalars().all()
    ]

    harness = parse_harness(user_setting.harness_json if user_setting else None)
    model_id, extract_key, extract_gateway = resolve_deconstruct(user_setting, harness, resolved_key)
    try:
        raw_items, latency_ms, repaired, warnings = await extract_components_via_vision(
            png_bytes=png_bytes,
            width=width,
            height=height,
            api_key=extract_key,
            gateway_base_url=extract_gateway,
            model_id=model_id,
            catalog_elements=catalog_elements,
            extra_prompt=harness.dc_extra_prompt,
        )
    except ValueError as exc:
        logger.warning("deconstruct extract rejected project=%s model=%s: %s", project_id, model_id, exc)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    items = [DeconstructItemOut(**row) for row in raw_items]
    matched_count = sum(1 for row in raw_items if row.get("matched_element_id"))
    logger.info(
        "deconstruct extract ok project=%s items=%d matched=%d repaired=%s latency_ms=%d warnings=%d",
        project_id, len(items), matched_count, repaired, latency_ms, len(warnings),
    )
    return DeconstructExtractOut(
        source_hash=body.source_hash,
        width=width,
        height=height,
        items=items,
        model=model_id,
        latency_ms=latency_ms,
        repaired=repaired,
        warnings=warnings,
    )


@app.post("/api/projects/{project_id}/deconstruct/crop", response_model=DeconstructCropOut)
async def crop_deconstruct_regions(
    project_id: str,
    body: DeconstructCropRequest,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_owned_project(db, project_id, user)
    try:
        source_path = resolve_reference_design_path(user.ldap_username, project_id, body.source_hash)
        crops_raw = crop_design_regions(source_path, body.items, user.ldap_username, project_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    return DeconstructCropOut(
        source_hash=body.source_hash,
        crops=[CroppedAssetOut(**c) for c in crops_raw],
    )


@app.post("/api/projects/{project_id}/deconstruct/promote", response_model=ElementOut, status_code=status.HTTP_201_CREATED)
async def promote_deconstruct_crop_to_shared(
    project_id: str,
    body: DeconstructPromoteRequest,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_owned_project(db, project_id, user)
    try:
        crop_path = get_nas_deconstruct_asset_path(user.ldap_username, project_id, "crops", body.crop_hash)
        shared_path = get_nas_element_image_path(body.crop_hash)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    if not crop_path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="私有裁片文件不存在，请先执行裁切")

    if not shared_path.exists():
        atomic_write_bytes(shared_path, crop_path.read_bytes())

    app_txt = (body.appearance_desc or "").strip()
    eff_txt = (body.effect_desc or "").strip()
    int_txt = (body.interaction_desc or "").strip()
    purpose_txt = (body.purpose or "").strip() or app_txt or body.name.strip()
    behavior_parts = [p for p in [eff_txt, int_txt] if p]
    behavior_txt = (body.behavior or "").strip() or "；".join(behavior_parts)
    desc_txt = (body.description or "").strip() or (
        f"{purpose_txt}；{behavior_txt}".strip("；") if (purpose_txt or behavior_txt) else body.name.strip()
    )

    el = SharedElement(
        name=body.name.strip(),
        category=body.category.strip() or "通用控件",
        purpose=purpose_txt,
        behavior=behavior_txt,
        appearance_desc=app_txt or None,
        effect_desc=eff_txt or None,
        interaction_desc=int_txt or None,
        base_width=body.base_width,
        base_height=body.base_height,
        element_kind=body.element_kind,
        description=desc_txt,
        image_hash=body.crop_hash,
        nas_image_path=str(shared_path),
        creator_ldap=user.ldap_username,
        version=1,
        is_deleted=False,
        is_preset=False,
    )
    db.add(el)
    await db.commit()
    await db.refresh(el)
    return _serialize_element(el, user.ldap_username)


@app.post("/api/projects/{project_id}/deconstruct/finalize-kinds")
async def finalize_deconstruct_element_kinds(
    project_id: str,
    body: DeconstructFinalizeKindsRequest,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Record user's chosen `element_kind` for linked shared elements in the current project's
    deconstruct session:
    - If a shared element currently has `element_kind IS None`, finalize it once in DB.
    - If it already has a non-null `element_kind`, NEVER overwrite the shared library row;
      only persist the per-project override so the current page rebuild honors the user's choice.
    """
    await _require_owned_project(db, project_id, user)
    overrides: dict[str, str] = {}
    finalized_ids: list[str] = []
    if body.items:
        ids = [it.element_id for it in body.items]
        res = await db.execute(
            select(SharedElement).where(
                SharedElement.id.in_(ids),
                SharedElement.is_deleted == False,  # noqa: E712
            )
        )
        by_id = {e.id: e for e in res.scalars().all()}
        dirty = False
        for it in body.items:
            kind = "texture" if it.element_kind == "texture" else "control"
            overrides[it.element_id] = kind
            el = by_id.get(it.element_id)
            if el is not None and el.element_kind is None:
                el.element_kind = kind
                el.updated_at = utcnow()
                finalized_ids.append(el.id)
                dirty = True
        if dirty:
            await db.commit()

    # Persist per-project kind overrides alongside project-private deconstruct crops
    crops_dir = get_nas_deconstruct_asset_path(user.ldap_username, project_id, "crops", "0" * 64).parent
    override_path = crops_dir.parent / "kind_overrides.json"
    atomic_write_text(override_path, json.dumps(overrides, ensure_ascii=False))
    return {"ok": True, "finalized_ids": finalized_ids}


# ---------------------------------------------------------------------------
# US-05 / US-06 / US-07 / US-09: Runs, SSE Stream with afterSeq, Cancel, Error Report
# ---------------------------------------------------------------------------
@app.get("/api/projects/{project_id}/runs", response_model=list[RunOut])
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
    return [_serialize_run(r, latest_map) for r in run_rows]


@app.post("/api/projects/{project_id}/sfs-runs", response_model=SfsRunOut, status_code=status.HTTP_202_ACCEPTED)
async def create_sfs_run(
    project_id: str,
    request: Request,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    project = await _require_owned_project(db, project_id, user)
    page = await _get_default_screen_page(db, project)
    return await _start_sfs_run(request, db, user, page)


async def _start_sfs_run(request: Request, db: AsyncSession, user: UserInfo, page: ProjectPage) -> SfsRunOut:
    content_type = request.headers.get("content-type", "").split(";", 1)[0].lower()
    uploads: list[tuple[str, bytes]] = []
    try:
        if content_type in {"multipart/form-data", "application/x-www-form-urlencoded"}:
            async with request.form() as form:
                fields = dict(form)
                if isinstance(fields.get("targets"), str):
                    fields["targets"] = json.loads(fields["targets"])
                body = SfsRunCreate.model_validate(fields)
                for item in form.getlist("files"):
                    if hasattr(item, "read"):
                        uploads.append((item.filename or "input.html", await item.read()))
        else:
            body = SfsRunCreate.model_validate_json(await request.body())
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors(include_input=False, include_url=False)) from exc
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=422, detail="组件列表格式错误") from exc
    run = await sfs_manager.start_run(
        db=db,
        user_ldap=user.ldap_username,
        page=page,
        source=body.source,
        version_num=body.version_num,
        include_session=body.include_session,
        instruction=body.instruction,
        files=uploads,
        targets=[item.model_dump() for item in body.targets],
        skill_override=body.skill_override,
    )
    return _serialize_sfs_run(run)


@app.get("/api/sfs-runs/{run_id}", response_model=SfsRunOut)
async def get_sfs_run(
    run_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    run = await sfs_manager.get_run(db, user.ldap_username, run_id)
    return _serialize_sfs_run(run)


# ---------------------------------------------------------------------------
# SFS Skill online viewing & editing (SKILL.md bodies under .claude/skills/)
# ---------------------------------------------------------------------------

class SfsSkillContentIn(BaseModel):
    content: str = Field(..., min_length=1, max_length=200_000)


@app.get("/api/sfs-skills")
async def list_sfs_skills(user: UserInfo = Depends(get_current_user)):
    """List available SFS skills with metadata; default skill is flagged."""
    return [get_skill_meta(skill_id, user.ldap_username) for skill_id in _SKILL_PATHS]


@app.get("/api/sfs-skills/{skill_id}")
async def get_sfs_skill(
    skill_id: str,
    user: UserInfo = Depends(get_current_user),
):
    """Return one skill's editable Markdown body (front-matter stripped)."""
    meta = get_skill_meta(skill_id, user.ldap_username)
    return {**meta, "content": read_skill_markdown(skill_id, user.ldap_username)}


@app.put("/api/sfs-skills/{skill_id}")
async def save_sfs_skill(
    skill_id: str,
    body: SfsSkillContentIn,
    user: UserInfo = Depends(get_current_user),
):
    """Persist an edited SKILL.md body; front-matter is preserved from the original file."""
    content = write_skill_markdown(skill_id, body.content, user.ldap_username)
    return {**get_skill_meta(skill_id, user.ldap_username), "content": content}


@app.get("/api/sfs-runs/{run_id}/stream")
async def stream_sfs_run(
    run_id: str,
    afterSeq: int = Query(default=0, ge=0),
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await sfs_manager.get_run(db, user.ldap_username, run_id)
    return EventSourceResponse(
        sfs_manager.stream(run_id, after_seq=afterSeq),
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/projects/{project_id}/runs", response_model=RunOut, status_code=status.HTTP_202_ACCEPTED)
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
    return _serialize_run(res.scalar_one())


@app.post("/api/runs/{run_id}/retry", response_model=RunOut, status_code=status.HTTP_202_ACCEPTED)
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
        return _serialize_run(res.scalar_one())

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
    return _serialize_run(res.scalar_one())


@app.post("/api/projects/{project_id}/import-html", response_model=ImportHtmlOut)
async def import_existing_html(
    project_id: str,
    body: ImportHtmlRequest,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Import an existing standalone HTML file into the current project as the next immutable version V{N}."""
    proj = await db.get(Project, project_id)
    if not proj or proj.owner_ldap != user.ldap_username:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="项目不存在或无访问权限")
    if proj.is_running:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="AI 任务运行中禁止导入覆盖当前工作区，请等待任务完成或先停止任务",
        )

    validation = validate_html_artifact(body.html)
    if not validation.ok:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="导入校验未通过：" + "；".join(validation.errors),
        )

    max_ver_res = await db.execute(
        select(func.coalesce(func.max(ProjectVersion.version_num), 0)).where(
            ProjectVersion.project_id == project_id
        )
    )
    next_ver = int(max_ver_res.scalar_one()) + 1

    nas_path = commit_html_to_nas_version(
        user.ldap_username, project_id, next_ver, validation.normalized_html
    )
    workdir = get_project_workdir(user.ldap_username, project_id)
    atomic_write_text(workdir / "index.html", validation.normalized_html)

    ver_row = ProjectVersion(
        project_id=project_id,
        version_num=next_ver,
        parent_version=proj.current_version,
        nas_path=str(nas_path),
        referenced_hashes=json.dumps(validation.referenced_hashes),
        run_id=None,
        prompt_summary=f"导入已有 HTML：{body.filename}",
        suggested_commit_message=suggest_for_html_import(body.filename),
    )
    db.add(ver_row)
    proj.current_version = next_ver
    proj.baseline_version = next_ver
    proj.pending_revert_note = None
    proj.updated_at = utcnow()
    await db.commit()
    await db.refresh(proj)
    await db.refresh(ver_row)

    return ImportHtmlOut(
        project=_serialize_project(proj),
        version=_serialize_version(ver_row, validation.referenced_hashes),
        warnings=validation.warnings,
    )


@app.post("/api/runs/{run_id}/cancel")
async def cancel_run(
    run_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    cancelled = await run_manager.cancel_run(db, user.ldap_username, run_id)
    return {"ok": True, "cancelled": cancelled}


@app.get("/api/runs/{run_id}/stream")
async def stream_run(
    run_id: str,
    afterSeq: int = Query(default=0, ge=0),
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    run = await db.get(Run, run_id)
    if not run or run.user_ldap != user.ldap_username:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="任务不存在或无权限订阅")

    return EventSourceResponse(
        run_manager.stream_events(run_id, after_seq=afterSeq),
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/api/runs/{run_id}/error-report")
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


# ---------------------------------------------------------------------------
# US-06 / US-08: Versions, Safe Preview (Base64 inline), Set Baseline, Offline Export
# ---------------------------------------------------------------------------
@app.get("/api/projects/{project_id}/versions", response_model=list[ProjectVersionOut])
async def list_versions(
    project_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj = await db.get(Project, project_id)
    if not proj or proj.owner_ldap != user.ldap_username:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="项目不存在或无访问权限")

    res = await db.execute(
        select(ProjectVersion)
        .where(ProjectVersion.project_id == project_id, ProjectVersion.is_deleted.is_(False))
        .order_by(ProjectVersion.version_num.desc())
    )
    return [_serialize_version(v) for v in res.scalars().all()]


@app.patch("/api/projects/{project_id}/versions/{version_num}/commit-message", response_model=ProjectVersionOut)
async def update_project_version_commit_message(
    project_id: str,
    body: CommitMessageUpdate,
    version_num: int = ApiPath(..., ge=1),
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj = await _require_owned_project(db, project_id, user)
    default_page = await _get_default_screen_page(db, proj)
    res = await db.execute(
        select(ProjectVersion).where(
            ProjectVersion.project_id == proj.id,
            ProjectVersion.page_id == default_page.id,
            ProjectVersion.is_deleted.is_(False),
            ProjectVersion.version_num == version_num,
        )
    )
    ver = res.scalar_one_or_none()
    if not ver:
        res_null = await db.execute(
            select(ProjectVersion).where(
                ProjectVersion.project_id == proj.id,
                ProjectVersion.page_id.is_(None),
                ProjectVersion.is_deleted.is_(False),
                ProjectVersion.version_num == version_num,
            )
        )
        ver = res_null.scalar_one_or_none()
    if not ver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"版本 V{version_num} 不存在")
    ver.commit_message = body.commit_message
    await db.commit()
    await db.refresh(ver)
    return _serialize_version(ver)


@app.get("/api/projects/{project_id}/versions/{version_num}/preview", response_class=HTMLResponse)
async def preview_version(
    project_id: str,
    version_num: int,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj = await db.get(Project, project_id)
    if not proj or proj.owner_ldap != user.ldap_username:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="项目不存在或无访问权限")

    res = await db.execute(
        select(ProjectVersion).where(
            ProjectVersion.project_id == project_id,
            ProjectVersion.is_deleted.is_(False),
            ProjectVersion.version_num == version_num,
        )
    )
    ver = res.scalar_one_or_none()
    if not ver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"版本 V{version_num} 不存在")

    try:
        html = read_nas_version_html(user.ldap_username, project_id, version_num, page_id=ver.page_id)
    except FileNotFoundError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="版本快照文件缺失")

    hashes = json.loads(ver.referenced_hashes or "[]")
    inlined_html = build_preview_html(
        html,
        hashes,
        asset_resolver=lambda h: resolve_project_asset_image_path(
            user.ldap_username, project_id, h, variant="original"
        ),
    )
    inlined_html = inject_pf_ids(inlined_html)
    return HTMLResponse(content=inlined_html)


@app.post("/api/projects/{project_id}/versions/{version_num}/visual-patch", response_model=ImportHtmlOut)
async def apply_version_visual_patch(
    project_id: str,
    version_num: int,
    body: VisualPatchRequest,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Route-B Visual Edit Write-Back:
    Surgically patches dragged/resized/reordered/text-edited `data-pf-id` elements
    back into the NAS HTML source, commits an immutable new version V{N+1} (parent=version_num),
    and syncs local SSD workdir so the next Claude Code --resume turn preserves all visual edits.
    """
    proj = await db.get(Project, project_id)
    if not proj or proj.owner_ldap != user.ldap_username:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="项目不存在或无访问权限")
    if proj.is_running:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="AI 任务运行中禁止保存可视化微调，请等待任务完成或先停止任务",
        )

    res = await db.execute(
        select(ProjectVersion).where(
            ProjectVersion.project_id == project_id,
            ProjectVersion.is_deleted.is_(False),
            ProjectVersion.version_num == version_num,
        )
    )
    ver = res.scalar_one_or_none()
    if not ver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"版本 V{version_num} 不存在")

    max_ver_res = await db.execute(
        select(func.coalesce(func.max(ProjectVersion.version_num), 0)).where(
            ProjectVersion.project_id == project_id
        )
    )
    next_ver = int(max_ver_res.scalar_one()) + 1

    prev_src_dir = get_nas_version_src_dir(user.ldap_username, project_id, version_num, page_id=ver.page_id)
    if prev_src_dir.is_dir() and (prev_src_dir / "index.html").is_file():
        # Phase 4 Multi-Screen Mode: preserve modular src/ isolation via src/visual_overrides.js
        next_src_dir = copy_nas_version_src(user.ldap_username, project_id, version_num, next_ver, page_id=ver.page_id)
        assert next_src_dir is not None
        overrides_path = next_src_dir / "visual_overrides.js"
        existing_js = overrides_path.read_text(encoding="utf-8", errors="replace") if overrides_path.exists() else ""
        atomic_write_text(overrides_path, build_visual_overrides_script(body.patches, existing_js))
        src_index_path = next_src_dir / "index.html"
        src_index_html = ensure_visual_overrides_script_tag(src_index_path.read_text(encoding="utf-8", errors="replace"))
        atomic_write_text(src_index_path, src_index_html)
        bundled_html, _ = bundle_local_workspace_html(src_index_html, next_src_dir)
        validation = validate_html_artifact(
            bundled_html,
            asset_resolver=lambda h: resolve_project_asset_image_path(user.ldap_username, project_id, h),
        )
        if not validation.ok:
            import shutil as _shutil
            _shutil.rmtree(next_src_dir, ignore_errors=True)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="可视化微调回写校验未通过：" + "；".join(validation.errors),
            )
        nas_path = commit_html_to_nas_version(
            user.ldap_username, project_id, next_ver, validation.normalized_html, page_id=ver.page_id
        )
        sync_baseline_to_workdir(user.ldap_username, project_id, next_ver, page_id=ver.page_id)
    else:
        try:
            raw_html = read_nas_version_html(user.ldap_username, project_id, version_num, page_id=ver.page_id)
        except FileNotFoundError:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="版本快照文件缺失")

        patched_html = apply_visual_patches(raw_html, body.patches)
        validation = validate_html_artifact(
            patched_html,
            asset_resolver=lambda h: resolve_project_asset_image_path(user.ldap_username, project_id, h),
        )
        if not validation.ok:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="可视化微调回写校验未通过：" + "；".join(validation.errors),
            )

        nas_path = commit_html_to_nas_version(
            user.ldap_username, project_id, next_ver, validation.normalized_html, page_id=ver.page_id
        )
        workdir = get_project_workdir(user.ldap_username, project_id)
        atomic_write_text(workdir / "index.html", validation.normalized_html)

    summary_txt = body.summary.strip() or f"可视化拖拽微调（基于 V{version_num}，修改 {len(body.patches)} 处控件）"
    ver_row = ProjectVersion(
        project_id=project_id,
        page_id=ver.page_id,
        version_num=next_ver,
        parent_version=version_num,
        nas_path=str(nas_path),
        referenced_hashes=json.dumps(validation.referenced_hashes),
        run_id=None,
        prompt_summary=summary_txt[:240],
        suggested_commit_message=suggest_for_visual_patch(body.patches),
    )
    db.add(ver_row)
    proj.current_version = next_ver
    proj.baseline_version = next_ver
    proj.pending_revert_note = (
        f"用户在画布中对 V{version_num} 进行了可视化微调（{summary_txt}），"
        f"已保存为最新基准 V{next_ver}（见 <style id=\"pf-visual-overrides\"> 与 DOM 更新），"
        f"请保留这些位置/尺寸/文案调整并继续后续迭代。"
    )
    proj.updated_at = utcnow()
    await db.commit()
    await db.refresh(proj)
    await db.refresh(ver_row)

    return ImportHtmlOut(
        project=_serialize_project(proj),
        version=_serialize_version(ver_row, validation.referenced_hashes),
        warnings=validation.warnings,
    )


@app.post("/api/projects/{project_id}/baseline", response_model=ProjectOut)
async def set_project_baseline(
    project_id: str,
    body: SetBaselineRequest,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj = await db.get(Project, project_id)
    if not proj or proj.owner_ldap != user.ldap_username:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="项目不存在或无访问权限")
    if proj.is_running:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="AI 任务运行中，无法切换基线版本",
        )

    res = await db.execute(
        select(ProjectVersion).where(
            ProjectVersion.project_id == project_id,
            ProjectVersion.is_deleted.is_(False),
            ProjectVersion.version_num == body.version_num,
        )
    )
    ver = res.scalar_one_or_none()
    if not ver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"版本 V{body.version_num} 不存在")

    # Restore local SSD workdir to target historical version while KEEPING session_id context (US-06)
    restore_workdir_from_version(user.ldap_username, project_id, body.version_num, page_id=ver.page_id)

    proj.baseline_version = body.version_num
    if body.version_num < proj.current_version:
        proj.pending_revert_note = (
            f"用户主动将当前基线从 V{proj.current_version} 回滚至历史版本 V{body.version_num} 继续修改。"
            f"磁盘上的 index.html 已还原为 V{body.version_num}，请以此作为唯一事实代码基准。"
        )
    else:
        proj.pending_revert_note = None
    if ver.page_id:
        page = await db.get(ProjectPage, ver.page_id)
        if page:
            page.baseline_version = body.version_num
            page.pending_revert_note = proj.pending_revert_note
            page.updated_at = utcnow()
    proj.updated_at = utcnow()
    await db.commit()
    await db.refresh(proj)
    return _serialize_project(proj)


@app.get("/api/projects/{project_id}/versions/{version_num}/export")
async def export_version_offline(
    project_id: str,
    version_num: int,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj = await db.get(Project, project_id)
    if not proj or proj.owner_ldap != user.ldap_username:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="项目不存在或无访问权限")

    res = await db.execute(
        select(ProjectVersion).where(
            ProjectVersion.project_id == project_id,
            ProjectVersion.is_deleted.is_(False),
            ProjectVersion.version_num == version_num,
        )
    )
    ver = res.scalar_one_or_none()
    if not ver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"版本 V{version_num} 不存在")

    html = read_nas_version_html(user.ldap_username, project_id, version_num, page_id=ver.page_id)
    hashes = json.loads(ver.referenced_hashes or "[]")
    data, media_type, filename = build_offline_export_package(
        html,
        proj.name,
        version_num,
        hashes,
        asset_resolver=lambda h: resolve_project_asset_image_path(
            user.ldap_username, project_id, h, variant="original"
        ),
    )
    encoded = quote(filename)
    return Response(
        content=data,
        media_type=media_type,
        headers={
            "Content-Disposition": f"attachment; filename=\"prototype_V{version_num}{Path(filename).suffix}\"; filename*=UTF-8''{encoded}",
        },
    )



# ---------------------------------------------------------------------------
# Phase 4 v2.0: Pure REST Page-Scoped Routes (/api/pages/{page_id}/...)
# ---------------------------------------------------------------------------
@app.get("/api/pages/{page_id}/designs", response_model=list[ProjectDesignOut])
async def list_page_designs(
    page_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, pg = await _require_owned_page(db, page_id, user)
    res = await db.execute(
        select(ProjectDesign)
        .where(ProjectDesign.page_id == pg.id)
        .order_by(ProjectDesign.sort_order.asc(), ProjectDesign.created_at.asc())
    )
    return [_serialize_project_design(d) for d in res.scalars().all()]


@app.post("/api/pages/{page_id}/designs", response_model=list[ProjectDesignOut], status_code=status.HTTP_201_CREATED)
async def upload_page_designs(
    page_id: str,
    files: list[UploadFile] = File(...),
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj, pg = await _require_owned_page(db, page_id, user)
    if not files:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="请至少上传一张设计稿图片")
    if len(files) > 20:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="单次最多批量上传 20 张设计稿")

    max_order_res = await db.execute(
        select(func.coalesce(func.max(ProjectDesign.sort_order), 0)).where(
            ProjectDesign.page_id == pg.id
        )
    )
    next_order = int(max_order_res.scalar_one())

    created: list[ProjectDesign] = []
    for f in files:
        raw = await f.read()
        if len(raw) > 5 * 1024 * 1024:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"设计稿「{f.filename or '未命名'}」超过 5MB 限制",
            )
        try:
            _, source_hash, png_bytes, width, height = normalize_design_image(raw)
            target = get_nas_deconstruct_asset_path(user.ldap_username, proj.id, "sources", source_hash)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

        if not target.exists():
            atomic_write_bytes(target, png_bytes)

        next_order += 1
        stem = Path(f.filename or f"设计稿_{next_order}").stem.strip() or f"设计稿_{next_order}"
        row = ProjectDesign(
            project_id=proj.id,
            page_id=pg.id,
            name=stem[:120],
            image_hash=source_hash,
            width=width,
            height=height,
            sort_order=next_order,
        )
        db.add(row)
        created.append(row)

    await db.commit()
    for row in created:
        await db.refresh(row)
    return [_serialize_project_design(d) for d in created]


@app.get("/api/pages/{page_id}/designs/{design_id}/image")
async def get_page_design_image(
    page_id: str,
    design_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj, pg = await _require_owned_page(db, page_id, user)
    design = await db.get(ProjectDesign, design_id)
    if not design or design.page_id != pg.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="设计稿不存在")
    path = get_nas_deconstruct_asset_path(user.ldap_username, proj.id, "sources", design.image_hash)
    if not path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="设计稿原图文件缺失")
    return FileResponse(
        path,
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=31536000, immutable"},
    )


@app.patch("/api/pages/{page_id}/designs/{design_id}", response_model=ProjectDesignOut)
async def rename_page_design(
    page_id: str,
    design_id: str,
    body: ProjectDesignRename,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, pg = await _require_owned_page(db, page_id, user)
    design = await db.get(ProjectDesign, design_id)
    if not design or design.page_id != pg.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="设计稿不存在")
    design.name = body.name.strip()
    await db.commit()
    await db.refresh(design)
    return _serialize_project_design(design)


@app.delete("/api/pages/{page_id}/designs/{design_id}")
async def delete_page_design(
    page_id: str,
    design_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, pg = await _require_owned_page(db, page_id, user)
    design = await db.get(ProjectDesign, design_id)
    if not design or design.page_id != pg.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="设计稿不存在")
    await db.delete(design)
    await db.commit()
    return {"ok": True, "deleted_id": design_id}


@app.get("/api/pages/{page_id}/runs", response_model=list[RunOut])
async def list_page_runs(
    page_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, pg = await _require_owned_page(db, page_id, user)
    res = await db.execute(
        select(Run)
        .options(selectinload(Run.events))
        .where(Run.page_id == pg.id)
        .order_by(Run.created_at.asc())
    )
    run_rows = list(res.scalars().all())
    latest_map = await _batch_latest_design_version_map(db, run_rows)
    return [_serialize_run(r, latest_map) for r in run_rows]


@app.post("/api/pages/{page_id}/runs", response_model=RunOut, status_code=status.HTTP_202_ACCEPTED)
async def create_page_run(
    page_id: str,
    body: RunCreate,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj, pg = await _require_owned_page(db, page_id, user)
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
    return _serialize_run(res.scalar_one())


@app.post("/api/pages/{page_id}/interaction-sections", response_model=list[RequirementSection])
async def organize_page_requirements(
    page_id: str,
    body: OrganizeRequirements,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_owned_page(db, page_id, user)
    setting = await db.get(UserSetting, user.ldap_username)
    key = _decrypt_main_key(setting)
    if not key:
        raise HTTPException(status_code=400, detail="请先配置模型密钥")
    model = (setting.preferred_model if setting else None) or _effective_locked_model()
    gateway = _resolve_gateway(setting)
    await db.rollback()
    try:
        return await organize_requirements(body, gateway, model, key)
    except (TimeoutError, httpx.TimeoutException) as exc:
        raise HTTPException(status_code=504, detail="AI 整理超时") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="模型服务暂时不可用") from exc
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise HTTPException(status_code=502, detail="AI 整理结果未通过完整性检查") from exc


@app.post("/api/pages/{page_id}/sfs-runs", response_model=SfsRunOut, status_code=status.HTTP_202_ACCEPTED)
async def create_page_sfs_run(
    page_id: str,
    request: Request,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, page = await _require_owned_page(db, page_id, user)
    return await _start_sfs_run(request, db, user, page)


@app.post("/api/pages/{page_id}/import-html", response_model=ImportHtmlOut, status_code=status.HTTP_201_CREATED)
async def import_page_html(
    page_id: str,
    body: ImportHtmlRequest,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj, pg = await _require_owned_page(db, page_id, user)
    if pg.is_running:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="当前页面 AI 任务运行中，无法导入 HTML，请等待任务完成或先停止任务",
        )
    validation = validate_html_artifact(
        body.html,
        asset_resolver=lambda h: resolve_project_asset_image_path(user.ldap_username, proj.id, h),
    )
    if not validation.ok:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="导入的 HTML 校验未通过：" + "；".join(validation.errors),
        )
    max_ver_res = await db.execute(
        select(func.coalesce(func.max(ProjectVersion.version_num), 0)).where(
            ProjectVersion.page_id == pg.id
        )
    )
    next_ver = int(max_ver_res.scalar_one()) + 1
    nas_path = commit_html_to_nas_version(
        user.ldap_username, proj.id, next_ver, validation.normalized_html, page_id=pg.id
    )
    workdir = get_project_workdir(user.ldap_username, proj.id, page_id=pg.id)
    atomic_write_text(workdir / "index.html", validation.normalized_html)

    fname = Path(body.filename or "imported.html").name[:80]
    ver_row = ProjectVersion(
        project_id=proj.id,
        page_id=pg.id,
        version_num=next_ver,
        parent_version=pg.baseline_version,
        nas_path=str(nas_path),
        referenced_hashes=json.dumps(validation.referenced_hashes),
        run_id=None,
        prompt_summary=f"手动导入 HTML：{fname}",
        suggested_commit_message=suggest_for_html_import(fname),
    )
    db.add(ver_row)
    pg.current_version = next_ver
    pg.baseline_version = next_ver
    pg.pending_revert_note = None
    pg.updated_at = utcnow()
    proj.updated_at = utcnow()
    await db.commit()
    await db.refresh(pg)
    await db.refresh(proj)
    await db.refresh(ver_row)
    pages = await _ensure_project_pages(db, proj)
    return ImportHtmlOut(
        project=_serialize_project(proj, pages),
        page=_serialize_page(pg),
        version=_serialize_version(ver_row, validation.referenced_hashes),
        warnings=validation.warnings,
    )


@app.get("/api/pages/{page_id}/versions", response_model=list[ProjectVersionOut])
async def list_page_versions(
    page_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, pg = await _require_owned_page(db, page_id, user)
    return await _list_alive_versions(db, pg.id)


async def _list_alive_versions(db: AsyncSession, page_id: str) -> list[ProjectVersionOut]:
    res = await db.execute(
        select(ProjectVersion)
        .where(ProjectVersion.page_id == page_id, ProjectVersion.is_deleted.is_(False))
        .order_by(ProjectVersion.version_num.desc())
    )
    return [_serialize_version(v) for v in res.scalars().all()]


@app.delete("/api/pages/{page_id}/versions/{version_num}", response_model=DeletePageVersionOut)
async def delete_page_version(
    page_id: str,
    version_num: int,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj, pg = await _require_owned_page(db, page_id, user)
    await db.refresh(pg, with_for_update=True)
    if pg.is_running or await db.scalar(
        select(Run.id).where(Run.page_id == pg.id, Run.status == "running").limit(1)
    ):
        raise HTTPException(status_code=409, detail="当前页面有任务正在运行，请等待结束后再删除版本")

    ver = await db.scalar(
        select(ProjectVersion).where(
            ProjectVersion.page_id == pg.id,
            ProjectVersion.version_num == version_num,
            ProjectVersion.is_deleted.is_(False),
        )
    )
    if ver is None:
        raise HTTPException(status_code=404, detail=f"版本 V{version_num} 不存在或已删除")

    default_page = await _get_default_screen_page(db, proj)
    # Keep the row so MAX(version_num) still reserves its number for future writes.
    ver.is_deleted = True
    await db.flush()
    versions = await _list_alive_versions(db, pg.id)
    latest_alive = versions[0].version_num if versions else 0
    pg.current_version = latest_alive
    if pg.baseline_version == version_num:
        pg.baseline_version = latest_alive
    if not latest_alive:
        pg.pending_revert_note = None
    if default_page.id == pg.id:
        proj.current_version = pg.current_version
        proj.baseline_version = pg.baseline_version
        if not latest_alive:
            proj.pending_revert_note = None
    pg.updated_at = proj.updated_at = utcnow()
    await db.commit()
    return DeletePageVersionOut(
        deleted_version_num=version_num, page=_serialize_page(pg), versions=versions
    )


@app.patch("/api/pages/{page_id}/versions/{version_num}/commit-message", response_model=ProjectVersionOut)
async def update_page_version_commit_message(
    page_id: str,
    body: CommitMessageUpdate,
    version_num: int = ApiPath(..., ge=1),
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, pg = await _require_owned_page(db, page_id, user)
    res = await db.execute(
        select(ProjectVersion).where(
            ProjectVersion.page_id == pg.id,
            ProjectVersion.is_deleted.is_(False),
            ProjectVersion.version_num == version_num,
        )
    )
    ver = res.scalar_one_or_none()
    if not ver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"版本 V{version_num} 不存在")
    ver.commit_message = body.commit_message
    await db.commit()
    await db.refresh(ver)
    return _serialize_version(ver)


@app.get("/api/pages/{page_id}/versions/{version_num}/preview", response_class=HTMLResponse)
async def preview_page_version(
    page_id: str,
    version_num: int,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj, pg = await _require_owned_page(db, page_id, user)
    res = await db.execute(
        select(ProjectVersion).where(
            ProjectVersion.page_id == pg.id,
            ProjectVersion.is_deleted.is_(False),
            ProjectVersion.version_num == version_num,
        )
    )
    ver = res.scalar_one_or_none()
    if not ver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"版本 V{version_num} 不存在")
    try:
        html = read_nas_version_html(user.ldap_username, proj.id, version_num, page_id=pg.id)
    except FileNotFoundError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="版本快照文件缺失")
    hashes = json.loads(ver.referenced_hashes or "[]")
    inlined_html = build_preview_html(
        html,
        hashes,
        asset_resolver=lambda h: resolve_project_asset_image_path(
            user.ldap_username, proj.id, h, variant="original"
        ),
    )
    return HTMLResponse(content=inject_pf_ids(inlined_html))


@app.post("/api/pages/{page_id}/versions/{version_num}/visual-patch", response_model=ImportHtmlOut)
async def apply_page_version_visual_patch(
    page_id: str,
    version_num: int,
    body: VisualPatchRequest,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj, pg = await _require_owned_page(db, page_id, user)
    if pg.is_running:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="AI 任务运行中禁止保存可视化微调，请等待任务完成或先停止任务",
        )
    res = await db.execute(
        select(ProjectVersion).where(
            ProjectVersion.page_id == pg.id,
            ProjectVersion.is_deleted.is_(False),
            ProjectVersion.version_num == version_num,
        )
    )
    ver = res.scalar_one_or_none()
    if not ver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"版本 V{version_num} 不存在")

    max_ver_res = await db.execute(
        select(func.coalesce(func.max(ProjectVersion.version_num), 0)).where(
            ProjectVersion.page_id == pg.id
        )
    )
    next_ver = int(max_ver_res.scalar_one()) + 1

    next_src_dir = copy_nas_version_src(user.ldap_username, proj.id, version_num, next_ver, page_id=pg.id)
    if next_src_dir is not None:
        overrides_path = next_src_dir / "visual_overrides.js"
        existing_js = overrides_path.read_text(encoding="utf-8", errors="replace") if overrides_path.exists() else ""
        atomic_write_text(overrides_path, build_visual_overrides_script(body.patches, existing_js))
        src_index_path = next_src_dir / "index.html"
        src_index_html = ensure_visual_overrides_script_tag(src_index_path.read_text(encoding="utf-8", errors="replace"))
        atomic_write_text(src_index_path, src_index_html)
        bundled_html, _ = bundle_local_workspace_html(src_index_html, next_src_dir)
        validation = validate_html_artifact(
            bundled_html,
            asset_resolver=lambda h: resolve_project_asset_image_path(user.ldap_username, proj.id, h),
        )
        if not validation.ok:
            import shutil as _shutil
            _shutil.rmtree(next_src_dir, ignore_errors=True)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="可视化微调回写校验未通过：" + "；".join(validation.errors),
            )
        nas_path = commit_html_to_nas_version(
            user.ldap_username, proj.id, next_ver, validation.normalized_html, page_id=pg.id
        )
        sync_baseline_to_workdir(user.ldap_username, proj.id, next_ver, page_id=pg.id)
    else:
        try:
            raw_html = read_nas_version_html(user.ldap_username, proj.id, version_num, page_id=pg.id)
        except FileNotFoundError:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="版本快照文件缺失")
        patched_html = apply_visual_patches(raw_html, body.patches)
        validation = validate_html_artifact(
            patched_html,
            asset_resolver=lambda h: resolve_project_asset_image_path(user.ldap_username, proj.id, h),
        )
        if not validation.ok:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="可视化微调回写校验未通过：" + "；".join(validation.errors),
            )
        nas_path = commit_html_to_nas_version(
            user.ldap_username, proj.id, next_ver, validation.normalized_html, page_id=pg.id
        )
        workdir = get_project_workdir(user.ldap_username, proj.id, page_id=pg.id)
        atomic_write_text(workdir / "index.html", validation.normalized_html)

    summary_txt = body.summary.strip() or f"可视化拖拽微调（基于 V{version_num}，修改 {len(body.patches)} 处控件）"
    ver_row = ProjectVersion(
        project_id=proj.id,
        page_id=pg.id,
        version_num=next_ver,
        parent_version=version_num,
        nas_path=str(nas_path),
        referenced_hashes=json.dumps(validation.referenced_hashes),
        run_id=None,
        prompt_summary=summary_txt[:240],
        suggested_commit_message=suggest_for_visual_patch(body.patches),
    )
    db.add(ver_row)
    pg.current_version = next_ver
    pg.baseline_version = next_ver
    pg.pending_revert_note = (
        f"用户在画布中对 V{version_num} 进行了可视化微调（{summary_txt}），"
        f"已保存为最新基准 V{next_ver}（见 <style id=\"pf-visual-overrides\"> 与 DOM 更新），"
        f"请保留这些位置/尺寸/文案调整并继续后续迭代。"
    )
    pg.updated_at = utcnow()
    proj.updated_at = utcnow()
    await db.commit()
    await db.refresh(pg)
    await db.refresh(proj)
    await db.refresh(ver_row)
    pages = await _ensure_project_pages(db, proj)
    return ImportHtmlOut(
        project=_serialize_project(proj, pages),
        page=_serialize_page(pg),
        version=_serialize_version(ver_row, validation.referenced_hashes),
        warnings=validation.warnings,
    )


@app.post("/api/pages/{page_id}/baseline", response_model=PageOut)
async def set_page_baseline(
    page_id: str,
    body: SetBaselineRequest,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj, pg = await _require_owned_page(db, page_id, user)
    if pg.is_running:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="AI 任务运行中，无法切换基线版本",
        )
    res = await db.execute(
        select(ProjectVersion).where(
            ProjectVersion.page_id == pg.id,
            ProjectVersion.is_deleted.is_(False),
            ProjectVersion.version_num == body.version_num,
        )
    )
    ver = res.scalar_one_or_none()
    if not ver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"版本 V{body.version_num} 不存在")
    restore_workdir_from_version(user.ldap_username, proj.id, body.version_num, page_id=pg.id)
    pg.baseline_version = body.version_num
    if body.version_num < pg.current_version:
        pg.pending_revert_note = (
            f"用户主动将当前基线从 V{pg.current_version} 回滚至历史版本 V{body.version_num} 继续修改。"
            f"磁盘上的代码已还原为 V{body.version_num}，请以此作为唯一事实代码基准。"
        )
    else:
        pg.pending_revert_note = None
    pg.updated_at = utcnow()
    await db.commit()
    await db.refresh(pg)
    return _serialize_page(pg)


@app.get("/api/pages/{page_id}/versions/{version_num}/export")
async def export_page_version_offline(
    page_id: str,
    version_num: int,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj, pg = await _require_owned_page(db, page_id, user)
    res = await db.execute(
        select(ProjectVersion).where(
            ProjectVersion.page_id == pg.id,
            ProjectVersion.is_deleted.is_(False),
            ProjectVersion.version_num == version_num,
        )
    )
    ver = res.scalar_one_or_none()
    if not ver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"版本 V{version_num} 不存在")
    html = read_nas_version_html(user.ldap_username, proj.id, version_num, page_id=pg.id)
    hashes = json.loads(ver.referenced_hashes or "[]")
    export_title = f"{proj.name}_{pg.name}" if pg.page_type == "screen" else f"{proj.name}_联调原型"
    data, media_type, filename = build_offline_export_package(
        html,
        export_title,
        version_num,
        hashes,
        asset_resolver=lambda h: resolve_project_asset_image_path(
            user.ldap_username, proj.id, h, variant="original"
        ),
    )
    encoded = quote(filename)
    return Response(
        content=data,
        media_type=media_type,
        headers={
            "Content-Disposition": f"attachment; filename=\"prototype_V{version_num}{Path(filename).suffix}\"; filename*=UTF-8''{encoded}",
        },
    )


# ---------------------------------------------------------------------------
# Phase 5: MasterGo MCP Direct Import Endpoints
# ---------------------------------------------------------------------------
async def _require_mastergo_token(db: AsyncSession, user: UserInfo) -> str:
    row = await db.get(UserSetting, user.ldap_username)
    if not row or not row.mastergo_token_encrypted:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="尚未配置 MasterGo 个人访问令牌，请先点击右上角「设置」保存您的 MasterGo Token。",
        )
    try:
        token = decrypt_api_key(row.mastergo_token_encrypted).strip()
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="MasterGo 令牌解密失败，请在设置中重新保存。",
        ) from exc
    if not token:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="MasterGo 个人访问令牌为空，请在设置中重新保存。",
        )
    return token


@app.post("/api/projects/{project_id}/mastergo/pages", response_model=MasterGoPagesOut)
async def list_mastergo_page_layers(
    project_id: str,
    body: MasterGoPagesRequest,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_owned_project(db, project_id, user)
    try:
        parsed = parse_mastergo_url(body.url)
    except MasterGoUrlError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=exc.message) from exc

    if parsed.resolved_layer_id:
        return MasterGoPagesOut(
            file_id=parsed.file_id,
            page_id=parsed.page_id,
            resolved_layer_id=parsed.resolved_layer_id,
            layers=[
                MasterGoLayerItem(
                    id=parsed.resolved_layer_id,
                    name=f"目标画板 ({parsed.resolved_layer_id})",
                    type="FRAME",
                )
            ],
        )

    token = await _require_mastergo_token(db, user)
    try:
        async with MasterGoMCPClient(token) as client:
            raw_layers = await client.list_page_layers(parsed.file_id, parsed.page_id or "")
    except MasterGoError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=exc.message) from exc

    return MasterGoPagesOut(
        file_id=parsed.file_id,
        page_id=parsed.page_id,
        resolved_layer_id=None,
        layers=[MasterGoLayerItem(**item) for item in raw_layers],
    )


@app.post(
    "/api/projects/{project_id}/mastergo/import",
    response_model=MasterGoBundleOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def start_mastergo_import(
    project_id: str,
    body: MasterGoImportRequest,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj = await _require_owned_project(db, project_id, user)
    pg = await db.get(ProjectPage, body.page_id)
    if not pg or pg.project_id != proj.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标页面不存在或无权访问")
    if pg.page_type != "screen" or pg.current_version != 0 or pg.baseline_version != 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="仅允许在空白普通页面（screen）导入 MasterGo 生成 V1；已有版本页面或联调原型页不支持导入。",
        )
    if pg.is_running:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="该页面有正在运行中的生成任务，请稍后再导入 MasterGo。",
        )

    try:
        parsed = parse_mastergo_url(body.url)
    except MasterGoUrlError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=exc.message) from exc

    target_layer_id = (body.layer_id or "").strip() or parsed.resolved_layer_id
    if not target_layer_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="缺少目标画板 layer_id，请先选择要导入的画板。",
        )

    token = await _require_mastergo_token(db, user)
    if mastergo_import_manager.has_active_import(user.ldap_username):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="您当前已有进行中的 MasterGo 导入任务，请等待完成或先取消后再发起新导入。",
        )

    bundle = MasterGoBundle(
        project_id=proj.id,
        page_id=pg.id,
        user_ldap=user.ldap_username,
        state="QUEUED",
        file_id=parsed.file_id,
        page_node_id=parsed.page_id,
        layer_id=target_layer_id,
    )
    db.add(bundle)
    await db.commit()
    await db.refresh(bundle)

    mastergo_import_manager.start_background_import(
        bundle_id=bundle.id,
        user_ldap=user.ldap_username,
        project_id=proj.id,
        file_id=parsed.file_id,
        layer_id=target_layer_id,
        decrypted_token=token,
        optional_reference_image_hash=(body.optional_reference_image_hash or "").strip().lower() or None,
    )
    return serialize_bundle_out(bundle)


@app.get("/api/projects/{project_id}/mastergo/bundles/{bundle_id}", response_model=MasterGoBundleOut)
async def get_mastergo_bundle(
    project_id: str,
    bundle_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_owned_project(db, project_id, user)
    bundle = await db.get(MasterGoBundle, bundle_id)
    if not bundle or bundle.project_id != project_id or bundle.user_ldap != user.ldap_username:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="MasterGo 快照不存在或无权访问")
    if (
        bundle.state == "READY"
        and bundle.expires_at is not None
        and (_as_utc(bundle.expires_at) or bundle.expires_at) < utcnow()
    ):
        bundle.state = "EXPIRED"
        bundle.updated_at = utcnow()
        await db.commit()
        await db.refresh(bundle)
    return serialize_bundle_out(bundle)


@app.post("/api/projects/{project_id}/mastergo/bundles/{bundle_id}/cancel", response_model=MasterGoBundleOut)
async def cancel_mastergo_bundle(
    project_id: str,
    bundle_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_owned_project(db, project_id, user)
    bundle = await db.get(MasterGoBundle, bundle_id)
    if not bundle or bundle.project_id != project_id or bundle.user_ldap != user.ldap_username:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="MasterGo 快照不存在或无权访问")
    if bundle.state in ("QUEUED", "FETCHING", "LOCALIZING"):
        await mastergo_import_manager.cancel_import(bundle.id, user.ldap_username, project_id)
        await db.refresh(bundle)
    return serialize_bundle_out(bundle)


@app.get("/api/pages/{page_id}/mastergo/latest-bundle", response_model=Optional[MasterGoBundleOut])
async def get_page_latest_mastergo_bundle(
    page_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj, pg = await _require_owned_page(db, page_id, user)
    if pg.page_type != "screen" or pg.current_version != 0 or pg.baseline_version != 0:
        return None
    res = await db.execute(
        select(MasterGoBundle)
        .where(
            MasterGoBundle.project_id == proj.id,
            MasterGoBundle.page_id == pg.id,
            MasterGoBundle.user_ldap == user.ldap_username,
            MasterGoBundle.state == "READY",
        )
        .order_by(MasterGoBundle.created_at.desc())
        .limit(1)
    )
    bundle = res.scalar_one_or_none()
    if not bundle:
        return None
    if bundle.expires_at is not None and (_as_utc(bundle.expires_at) or bundle.expires_at) < utcnow():
        bundle.state = "EXPIRED"
        bundle.updated_at = utcnow()
        await db.commit()
        return None
    return serialize_bundle_out(bundle)


# ---------------------------------------------------------------------------
# Packaged Frontend Static Serving (Single-Container / Standalone Delivery)
# ---------------------------------------------------------------------------
_dist_dir = Path(settings.frontend_dist_dir)
_SPA_STATIC_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico",
    ".css", ".js", ".mjs", ".map",
    ".woff", ".woff2", ".ttf", ".eot",
    ".json", ".xml", ".pdf", ".zip",
}

if _dist_dir.exists() and (_dist_dir / "index.html").exists():
    assets_dir = _dist_dir / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend-assets")


@app.get("/{full_path:path}", include_in_schema=False)
async def serve_spa(full_path: str):
    rel = full_path.lstrip("/")
    if (
        rel == "api"
        or rel.startswith(("api/", ".context/", "data:"))
        or len(full_path) > 1024
        or any(len(seg.encode("utf-8")) > 255 for seg in full_path.split("/"))
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")

    try:
        index_file = _dist_dir / "index.html"
        if not index_file.is_file():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
        if rel:
            dist_root = _dist_dir.resolve()
            candidate = (_dist_dir / rel).resolve()
            candidate.relative_to(dist_root)
            if candidate.is_file():
                return FileResponse(candidate)
    except HTTPException:
        raise
    except (ValueError, OSError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")

    if rel and Path(rel).suffix.lower() in _SPA_STATIC_EXTS:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")

    return FileResponse(_dist_dir / "index.html", headers={"Cache-Control": "no-cache"})
