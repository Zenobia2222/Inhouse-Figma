"""Orchestrate prototype generation and visual refinement."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, AsyncIterator, Callable, Literal, Optional

import httpx
from fastapi import HTTPException, status
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.commit_suggester import (
    fallback_suggest_from_prompt,
    schedule_ai_commit_suggestion,
)
from app.config import settings
from app.crypto import decrypt_api_key
from app.database import async_session_factory
from app.harness import (
    DEFAULT_FIDELITY_TARGET,
    DEFAULT_RSI_ROUNDS,
    MAX_RSI_ROUNDS,
    Attachment,
    FailureCategory,
    UsageStats,
    clean_gateway_url,
    is_v0_static_reconstruction,
    parse_harness,
    resolve_deconstruct,
    resolve_model_profile,
    should_run_visual_rsi,
    should_verify_interactions,
    telemetry,
)
from app.harness.profiles import generation_kind
from app.mastergo_pipeline import get_nas_mastergo_bundle_dir
from app.mastergo_preflight import run_mastergo_preflight
from app.models import (
    AssemblyPlan,
    AssemblySession,
    MasterGoBundle,
    Project,
    ProjectDesign,
    ProjectPage,
    ProjectVersion,
    Run,
    RunEvent,
    SharedElement,
    UserSetting,
    new_id,
    utcnow,
)
from app.runners import get_agent_runner
from app.runners.base import BaseAgentRunner, CardStatus, CardType
from app.runners.codex_cli import CodexRunError, PrototypeRunContext
from app.sanitizer import humanize_error, sanitize_text
from app.schemas import (
    AssemblyFlowSpec,
    StandardTraceEvent,
    validate_flow_spec_against_snapshots,
)
from app.services import assembly_host
from app.services.design_library_service import get_library_version
from app.services.version_write_service import is_primary_screen as page_is_primary
from app.services.version_write_service import (
    page_version_write_lock,
    project_rw_lock,
    require_live_project,
    require_redesign_v1,
    version_write,
)
from app.storage import (
    archive_nas_version_snapshot,
    atomic_write_bytes,
    atomic_write_text,
    clean_flow_entry,
    clear_workdir_mastergo_context,
    commit_html_to_nas_version,
    commit_workspace_src_to_nas_version,
    get_nas_deconstruct_asset_path,
    has_modular_workspace_sources,
    prepare_flow_source_snapshot,
    prepare_run_element_snapshot,
    resolve_project_asset_image_path,
    resolve_reference_design_path,
    restore_workdir_from_version,
    sync_baseline_to_workdir,
    sync_workdir_assets_to_project_crops,
)
from app.storage import (
    get_nas_version_src_dir as get_nas_version_src_dir,  # Preserve the existing patch point.
)
from app.validator import (
    ValidationResult,
    build_preview_html,
    bundle_local_workspace_html,
    validate_html_artifact,
)
from app.visual_editor import inject_pf_ids
from app.visual_rsi import (
    build_rsi_refine_prompt,
    candidate_rank_key,
    compute_pixel_fidelity,
    render_html_to_png_and_metrics,
    run_visual_critic,
)

if TYPE_CHECKING:
    from app.rendering.css_calibrator import MicroCalibrationResult
    from app.visual_rsi import (
        PixelFidelityResult,
        RenderAuditResult,
        VisualCritiqueResult,
    )

logger = logging.getLogger(__name__)

# Legacy design-library callers still access this module attribute.
_is_v0_static_reconstruction = is_v0_static_reconstruction


def _workspace_entries(root: Path):
    """Walk publishable sources bottom-up without following workspace links."""
    for path in root.iterdir():
        if path.name.startswith(".") or path.name == "__pycache__":
            continue
        if not path.is_symlink() and path.is_dir():
            yield from _workspace_entries(path)
        yield path


def normalize_section_labels(html: str) -> str:
    """Remove redundant labels only when the corresponding section has content."""
    # A section label immediately before its element is documentation.
    # Keep standalone skeleton tokens (including TODO) for the validator.
    html = re.sub(
        r"<!--\s*(header|footer|main|body)\s*-->(?=\s*<\1(?:\s[^>]*)?>\s*[^<\s]|\s*<\1(?:\s[^>]*)?>\s*<[a-z])",
        "", html, flags=re.I,
    )
    # Generated static templates often use a labelled wrapper rather than
    # a semantic tag. Keep the validator in charge of actual placeholders.
    html = re.sub(
        r"""<!--\s*(header|footer|main|sidebar|content|topbar)\s*-->(?=\s*<(div|section|aside|nav)\b[^>]{0,400}\b(?:id|class)=["'][^"']{0,120}\b\1\b[^"']*["'][^>]*>\s*(?:[^<\s]|<[a-z]))""",
        "", html, flags=re.I,
    )
    return html


def review_strips(render_path: str, strips: list[dict]) -> list[str]:
    """Attach at most two distinct comparisons from the selected RSI round."""
    stem = render_path.replace("v0_render_", "v0_zoom_").removesuffix(".png")
    paths = (strip["rel_path"] for strip in strips)
    return list(dict.fromkeys(path for path in paths if re.fullmatch(re.escape(stem) + r"_\d+\.png", path)))[:2]


def _snapshot_rsi_files(workdir: Path) -> dict[str, bytes]:
    files = {}
    root_resolved = workdir.resolve()
    for path in _workspace_entries(workdir):
        if path.is_symlink():
            try:
                target_resolved = path.resolve()
            except OSError as exc:
                raise ValueError("RSI 候选文件不能包含符号链接") from exc
            if target_resolved.is_relative_to(root_resolved):
                # Clean up benign intra-workspace convenience links (e.g. `ln -s .context/elements assets`)
                # instead of discarding the entire generated prototype.
                path.unlink(missing_ok=True)
                continue
            raise ValueError("RSI 候选文件不能包含符号链接")
        if path.is_file():
            files[path.relative_to(workdir).as_posix()] = path.read_bytes()
    return files


def _same_css_render(previous, current, old_png, new_png):
    """Only deduplicate CSS-only edits. HTML and scripts can change behavior invisibly."""
    if any(previous.get(k) != current.get(k) for k in previous.keys() | current.keys() if k != "styles.css"):
        return False
    from PIL import Image, ImageChops
    try:
        with Image.open(old_png) as a, Image.open(new_png) as b:
            return a.size == b.size and not ImageChops.difference(
                a.convert("RGB"), b.convert("RGB")
            ).getbbox()
    except (OSError, ValueError):
        return False


def _restore_rsi_files(workdir: Path, snapshot: dict[str, bytes] | dict[str, str]) -> None:
    # Legacy text snapshots only described generated HTML/CSS/JS sources.
    partial = any(isinstance(value, str) for value in snapshot.values())
    for path in _workspace_entries(workdir):
        name = path.relative_to(workdir).as_posix()
        if path.is_symlink():
            path.unlink()
        elif path.is_dir():
            if not any(path.iterdir()):
                path.rmdir()
        elif name not in snapshot and (not partial or path.suffix in {".html", ".css", ".js"}):
            path.unlink()
    for name, data in snapshot.items():
        atomic_write_bytes(workdir / name, data if isinstance(data, bytes) else data.encode())


def _record(method: str, run_id: str, **fields) -> None:
    """Enqueue only. Export failures must never change a run's outcome."""
    try:
        getattr(telemetry, method)(run_id, **fields)
    except (Exception, asyncio.CancelledError):
        logger.warning("Telemetry unavailable for %s", method)


def _controls_verified(result: dict | None) -> bool:
    """Press feedback is testable even without a destination or business action."""
    if not result:
        return False
    if result.get("mode") != "native_controls":
        return bool(result.get("passed"))
    actions = result.get("actions") or []
    checks = result.get("checks") or []
    return bool(
        actions and result.get("initial_unchanged") and not result.get("missing")
        and len(actions) == result.get("explicit_controls") == len(checks)
        and all(check.get("ok") for check in checks)
        and {a["id"] for a in actions} == {c["id"] for c in checks}
    )


async def _review_and_controls(review, controls):
    """Inspect one immutable candidate. Never allow either check to outlive it."""
    tasks = [asyncio.create_task(review), asyncio.create_task(controls)]
    try:
        return await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def _bounded_review(deadline, *, run_id="", observation_id="", **kwargs):
    async def review(timeout, attempt):
        start = time.monotonic()
        result = None
        try:
            result = await asyncio.wait_for(run_visual_critic(**kwargs), timeout=timeout)
            return result
        finally:
            if run_id:
                ok = bool(result and result.available)
                _record(
                    "record_generation", run_id, name="visual_critic", model=kwargs["model_id"],
                    observation_id=f"{observation_id}_critic_{attempt}", parent_observation_id=observation_id,
                    duration_ms=int((time.monotonic() - start) * 1000), ok=ok,
                    usage=getattr(result, "usage", UsageStats()), failure_category="none" if ok else "unavailable",
                )

    # Reserve time for restoring and persisting the selected version.
    budget = deadline - time.monotonic() - 5
    if budget < 1:
        return None
    try:
        result = await review(budget, 1)
        # Repairing truncated JSON cannot recover a judgement which was never
        # emitted. Reinspect the same pair of images once, without cherry-picking
        # any complete critiques, and without consuming the persistence reserve.
        remaining = deadline - time.monotonic() - 5
        if (not result.available and remaining >= 30
                and "JSON" in (result.error or "") and "评分字段" in result.error):
            logger.info("One additional visual review after incomplete scoring fields")
            try:
                second = await review(min(remaining, 65), 2)
            except (TimeoutError, ValueError, httpx.HTTPError):
                return result
            if second.available:
                second.latency_ms += result.latency_ms
                return second
        return result
    except (TimeoutError, ValueError, httpx.HTTPError):
        logger.warning("Visual review failed or exceeded the remaining run budget")
        return None



class RunEventBus:
    """
    In-memory fan-out pub/sub bus for real-time SSE subscribers (supports unlimited
    concurrent browser tabs watching the same run simultaneously) combined with DB
    `run_events` persistence for exact `afterSeq` catch-up on refresh/reconnect.
    """

    def __init__(self) -> None:
        self._subscribers: dict[str, set[asyncio.Queue[Optional[dict]]]] = {}

    def subscribe(self, run_id: str) -> asyncio.Queue[Optional[dict]]:
        q: asyncio.Queue[Optional[dict]] = asyncio.Queue(maxsize=256)
        self._subscribers.setdefault(run_id, set()).add(q)
        return q

    def unsubscribe(self, run_id: str, q: asyncio.Queue[Optional[dict]]) -> None:
        subs = self._subscribers.get(run_id)
        if subs:
            subs.discard(q)
            if not subs:
                self._subscribers.pop(run_id, None)

    def publish(self, run_id: str, message: Optional[dict]) -> None:
        """Publish an event dict, or None sentinel to signal stream completion."""
        subs = list(self._subscribers.get(run_id, ()))
        for q in subs:
            try:
                q.put_nowait(message)
            except asyncio.QueueFull:
                # Drop oldest if slow client, DB still holds complete history
                try:
                    q.get_nowait()
                    q.put_nowait(message)
                except Exception:
                    pass


def determine_generation_mode(
    page_type: str,
    has_modular_src: bool,
) -> Literal["single_page", "multi_screen"]:
    return "multi_screen" if page_type == "flow" or has_modular_src else "single_page"


@dataclass
class _RunSlot:
    project_id: str
    page_id: str
    is_primary_screen: bool
    mastergo_bundle_id: Optional[str]
    cleanup: Optional[asyncio.Task] = None


async def resolve_run_credentials(db: AsyncSession, user_ldap: str) -> tuple[Optional[UserSetting], str]:
    """Resolve the same BYOK policy for generation and discussion."""
    user_setting = await db.get(UserSetting, user_ldap)
    if user_setting and user_setting.api_key_encrypted:
        try:
            resolved_api_key = decrypt_api_key(user_setting.api_key_encrypted)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"API_KEY_REQUIRED: {exc}") from exc
    elif settings.require_byok:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="API_KEY_REQUIRED: 请先在右上角配置您的个人 API Key 后再生成",
        )
    else:
        resolved_api_key = settings.llm_api_key
    return user_setting, resolved_api_key


class ConcurrentRunManager:
    """
    Production Concurrency Engine (多开并发核心):
    1. Atomic DB Compare-And-Swap lock (`UPDATE projects SET is_running=TRUE WHERE id=? AND is_running=FALSE`)
       guarantees ZERO race condition even when 20+ concurrent requests hit the same project simultaneously.
    2. Different projects and different users execute truly in parallel under a bounded global Semaphore
       with completely isolated fixed local SSD workspaces (`/data/work/<user>/<project>/`).
    3. Every trace event gets a strictly monotonic `seq` persisted to `run_events` before broadcast.
    4. 180s hard timeout (`asyncio.wait_for`), user cancellation, validation failure, or runtime error
       ALL guarantee automatic rollback of workspace `index.html` and atomic release of `is_running=FALSE`.
    5. Startup recovery resets any orphaned `is_running=TRUE` locks left by a sudden process crash/restart.
    """

    def __init__(self) -> None:
        self.bus = RunEventBus()
        self._tasks: dict[str, asyncio.Task] = {}
        self._active_slots: dict[str, _RunSlot] = {}
        self._seq_counters: dict[str, int] = {}
        self._seq_locks: dict[str, asyncio.Lock] = {}

    @property
    def active_slot_count(self) -> int:
        return len(self._active_slots)

    @staticmethod
    def _auto_match_elements(prompt: str, candidates: list[SharedElement], max_pick: int = 3) -> list[SharedElement]:
        """Lightweight single-phase keyword/category matching for zero-friction element reuse (US-04)."""
        text = prompt.lower()
        scored: list[tuple[int, SharedElement]] = []
        synonym_hints = {
            "搜索": ["搜索", "查询", "检索", "search", "query", "keyword"],
            "筛选": ["筛选", "过滤", "状态", "filter", "tab", "标签", "条件"],
            "表格": ["表格", "列表", "清单", "table", "grid", "list", "发布单", "工单", "患者列表"],
            "抽屉": ["抽屉", "详情", "侧栏", "drawer", "detail", "sidebar", "面板"],
            "表单": ["表单", "录入", "新建", "编辑", "参数", "form", "input", "配置"],
            "反馈": ["提示", "弹窗", "toast", "告警", "状态反馈", "alert", "modal"],
        }
        for el in candidates:
            score = 0
            name_l = el.name.lower()
            if len(name_l) >= 2 and name_l in text:
                score += 4
            for key, words in synonym_hints.items():
                if key in el.name or key in el.category or key in (el.purpose or "") or key in el.description:
                    if any(w in text for w in words):
                        score += 2
            for tok in el.name.replace("（", " ").replace("）", " ").replace("/", " ").split():
                if len(tok) >= 2 and tok.lower() in text:
                    score += 2
            if score >= 2:
                scored.append((score, el))
        scored.sort(key=lambda x: (-x[0], not x[1].is_preset, x[1].name))
        return [el for _, el in scored[:max_pick]]

    async def recover_orphaned_runs(self) -> None:
        """Called during FastAPI lifespan startup to clear stale locks after unclean shutdown."""
        async with async_session_factory() as db:
            now = utcnow()
            rows = await db.execute(
                select(Run, ProjectVersion.version_num)
                .outerjoin(ProjectVersion, ProjectVersion.run_id == Run.id)
                .where(Run.status == "running")
            )
            for run, version in rows:
                run.finished_at = now
                if version is not None:
                    run.status = "success"
                    run.result_version = version
                    run.error_code = run.error_message_safe = run.error_detail_safe = None
                else:
                    run.status = "failed"
                    run.error_code = "SERVER_RESTART"
                    run.error_message_safe = "服务重启，进行中的任务已安全终止并自动保留上一版本。"
            await db.execute(
                update(ProjectPage)
                .where(ProjectPage.is_running == True)  # noqa: E712
                .values(is_running=False, active_run_id=None, updated_at=now)
            )
            await db.execute(
                update(Project)
                .where(Project.is_running == True)  # noqa: E712
                .values(is_running=False, active_run_id=None, updated_at=now)
            )
            await db.commit()

    async def _append_event(
        self,
        run_id: str,
        card_type: CardType,
        card_status: CardStatus,
        title: str,
        detail: str,
        duration_ms: int,
        rsi_stage: Optional[str] = None,
    ) -> StandardTraceEvent:
        lock = self._seq_locks.setdefault(run_id, asyncio.Lock())
        async with lock:
            seq = self._seq_counters.get(run_id, 0) + 1
            self._seq_counters[run_id] = seq
            ts = datetime.now(timezone.utc).isoformat()
            ev = StandardTraceEvent(
                run_id=run_id,
                seq=seq,
                card_type=card_type,
                status=card_status,
                title=sanitize_text(title, max_len=240),
                detail=sanitize_text(detail, max_len=3000),
                duration_ms=max(0, int(duration_ms)),
                timestamp=ts,
                rsi_stage=rsi_stage,
            )
            payload_str = ev.model_dump_json()

            async with async_session_factory() as db:
                db.add(
                    RunEvent(
                        run_id=run_id,
                        seq=seq,
                        card_type=card_type,
                        payload_json=payload_str,
                    )
                )
                await db.commit()

            self.bus.publish(run_id, {"event": "trace", "data": ev.model_dump()})
            return ev

    async def confirm_assembly(self, db, session, plan, page, key):
        """Reserve a slot and commit all records under caller-held project and page locks."""
        request = _RunRequest(
            user_ldap=session.owner_ldap, project_id=session.project_id, page_id=page.id,
            prompt=json.loads(plan.plan_json)["title"], element_ids=[], mode="create",
            viewport_width=1920, viewport_height=1200, base_version=0, auto_match_elements=False,
            profile_id=None, private_assets=None, reference_image_hash=None, reference_image_hashes=None,
            reference_designs=None, allow_deleted_design_versions=False, target_components=None,
            source_page_ids=None, mastergo_bundle_id=None, shared_placements=None,
        )
        setting, api_key = await request.resolve_credentials(db)
        run_id = new_id("run")
        run = Run(id=run_id, project_id=page.project_id, page_id=page.id, user_ldap=session.owner_ldap,
                  prompt=request.prompt, mode="create", run_kind="assembly", assembly_plan_id=plan.id,
                  viewport_width=request.viewport_width, viewport_height=request.viewport_height)
        if self.active_slot_count >= settings.max_concurrent_runs:
            raise HTTPException(429, "当前并发请求已达上限，请稍后重试")
        self._active_slots[run_id] = _RunSlot(page.project_id, page.id, False, None)
        try:
            page.is_running, page.active_run_id = True, run_id
            session.status = plan.status = "confirmed"
            plan.idempotency_key, plan.confirmed_at = key, utcnow()
            plan.target_page_id, plan.run_id = page.id, run_id
            db.add_all([page, run])
            await db.commit()
            request.dispatch(self, run, page, False, [], 0, 0, [], [], None, setting, api_key)
        except (Exception, asyncio.CancelledError):
            try:
                await db.rollback()
            finally:
                await asyncio.shield(self._undo_assembly_start(run_id))
            raise

    async def _undo_assembly_start(self, run_id: str) -> None:
        """Compensate only a durable, undispatched confirmation, including lost commit acknowledgements."""
        task = self._tasks.get(run_id)
        if task:
            task.cancel()
            return
        try:
            async with async_session_factory() as db:
                plan = await db.scalar(select(AssemblyPlan).where(AssemblyPlan.run_id == run_id))
                if not plan:
                    return
                page = await db.get(ProjectPage, plan.target_page_id, populate_existing=True)
                if not page or page.active_run_id != run_id or page.current_version:
                    return
                await db.execute(delete(Run).where(Run.id == run_id, Run.page_id == page.id))
                await db.execute(delete(ProjectPage).where(ProjectPage.id == page.id))
                await db.execute(update(AssemblySession).where(
                    AssemblySession.id == plan.session_id
                ).values(status="draft"))
                plan.status = "ready"
                plan.run_id = plan.target_page_id = plan.idempotency_key = plan.confirmed_at = None
                await db.commit()
        finally:
            self._active_slots.pop(run_id, None)

    async def start_run(
        self,
        db: AsyncSession,
        user_ldap: str,
        project_id: str,
        prompt: str,
        element_ids: list[str],
        mode: str = "auto",
        viewport_width: int = 1920,
        viewport_height: int = 1200,
        base_version: Optional[int] = None,
        auto_match_elements: bool = True,
        profile_id: Optional[str] = None,
        private_assets: Optional[list[dict]] = None,
        reference_image_hash: Optional[str] = None,
        reference_image_hashes: Optional[list[str]] = None,
        reference_designs: Optional[list[dict]] = None,
        allow_deleted_design_versions: bool = False,
        target_components: Optional[list[dict]] = None,
        page_id: Optional[str] = None,
        source_page_ids: Optional[list[str]] = None,
        mastergo_bundle_id: Optional[str] = None,
        shared_placements: Optional[list[dict]] = None,
    ) -> Run:
        request = _RunRequest(
            user_ldap=user_ldap,
            project_id=project_id,
            prompt=prompt,
            element_ids=element_ids,
            mode=mode,
            viewport_width=viewport_width,
            viewport_height=viewport_height,
            base_version=base_version,
            auto_match_elements=auto_match_elements,
            profile_id=profile_id,
            private_assets=private_assets,
            reference_image_hash=reference_image_hash,
            reference_image_hashes=reference_image_hashes,
            reference_designs=reference_designs,
            allow_deleted_design_versions=allow_deleted_design_versions,
            target_components=target_components,
            page_id=page_id,
            source_page_ids=source_page_ids,
            mastergo_bundle_id=mastergo_bundle_id,
            shared_placements=shared_placements,
        )

        target_page, screen_pages, is_primary_screen = await request.resolve_pages(db)
        assembly = target_page.origin_kind == "assembly"
        if assembly and (mode == "redesign" or mastergo_bundle_id):
            raise HTTPException(409, "组合页专注跨页交互与演示，请回源单页修改样式后刷新快照")
        if assembly and not (target_page.baseline_version if base_version is None else base_version):
            raise HTTPException(409, "组合页缺少可迭代的基线版本")
        clean_mg_bundle_id = await request.apply_mastergo(db, target_page)
        effective_baseline = target_page.baseline_version if base_version is None else base_version
        build_baseline = 0 if request.mode == "redesign" else effective_baseline
        ordered_refs = request.normalize_references(target_page, clean_mg_bundle_id, build_baseline)
        resolved_reference_images = await request.resolve_designs(db, target_page, ordered_refs)
        clean_source_page_ids, source_page_specs = request.flow_sources(target_page, screen_pages)
        user_setting, resolved_api_key = await request.resolve_credentials(db)

        # Validate effective base_version (already computed above)
        if target_page.page_type == "flow" and not build_baseline and not source_page_specs:
            raise HTTPException(status_code=400, detail="首次联调请至少选择一个已生成版本的单页。")
        if effective_baseline > 0:
            baseline_query = select(ProjectVersion.id).where(
                ProjectVersion.project_id == project_id,
                ProjectVersion.page_id == target_page.id,
                ProjectVersion.version_num == effective_baseline,
                ProjectVersion.is_deleted.is_(False),
            )
            if not await db.scalar(baseline_query):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"指定的基线版本 V{effective_baseline} 不存在",
                )

        validated_private = request.private_snapshots()
        selected_elements, shared_snapshots = await request.shared_snapshots(db, self, validated_private)
        all_snapshots = shared_snapshots + validated_private
        persisted_snapshots = request.persisted_snapshots(
            all_snapshots, resolved_reference_images, target_page, build_baseline
        )

        # ATOMIC compare-and-swap page mutex lock FIRST so duplicate clicks never burn global slots
        run_id = new_id("run")
        run = Run(
            id=run_id,
            project_id=project_id,
            page_id=target_page.id,
            user_ldap=user_ldap,
            prompt=prompt.strip(),
            run_kind="assembly" if assembly else "prototype",
            mode=request.mode,
            element_ids=json.dumps([e.id for e in selected_elements], ensure_ascii=False),
            element_snapshots_json=json.dumps(persisted_snapshots, ensure_ascii=False),
            source_page_ids_json=json.dumps(clean_source_page_ids, ensure_ascii=False),
            mastergo_bundle_id=clean_mg_bundle_id,
            viewport_width=request.viewport_width,
            viewport_height=request.viewport_height,
            baseline_version=effective_baseline,
            status="running",
        )
        slot = _RunSlot(project_id, target_page.id, is_primary_screen, clean_mg_bundle_id)
        async with project_rw_lock(project_id).shared(), page_version_write_lock(target_page.id):
            try:
                await require_live_project(db, project_id)
                if request.mode == "redesign":
                    await require_redesign_v1(db, project_id, target_page.id)
                if effective_baseline > 0 and not await db.scalar(baseline_query):
                    raise HTTPException(status_code=400, detail=f"指定的基线版本 V{effective_baseline} 不存在")
                await request.claim_page(db, run, target_page, clean_mg_bundle_id, is_primary_screen)
                # Check and reserve without yielding to another request on this event loop.
                if self.active_slot_count >= settings.max_concurrent_runs:
                    raise HTTPException(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        detail=f"TOO_MANY_REQUESTS: 当前并发请求已达上限（{settings.max_concurrent_runs}），请稍后重试",
                    )
                self._active_slots[run_id] = slot
                db.add(run)
                await db.commit()
            except (Exception, asyncio.CancelledError):
                try:
                    await db.rollback()
                finally:
                    if run_id in self._active_slots:
                        await asyncio.shield(self._recover_start(run_id))
                raise

        try:
            await db.refresh(run)
            request.dispatch(
                self, run, target_page, is_primary_screen, source_page_specs, effective_baseline,
                build_baseline, all_snapshots, resolved_reference_images, clean_mg_bundle_id,
                user_setting, resolved_api_key,
            )
        except (Exception, asyncio.CancelledError):
            task = self._tasks.get(run_id)
            if task:
                task.cancel()
            await asyncio.shield(self._schedule_finish(run_id, "failed", "START_FAILED", "任务启动失败，请稍后重试。"))
            raise
        return run

    async def _recover_start(self, run_id: str) -> None:
        # A lost commit acknowledgement can leave a durable running row.
        try:
            async with async_session_factory() as check:
                persisted = await check.get(Run, run_id)
        except (Exception, asyncio.CancelledError):
            logger.exception("Cannot verify run start: %s", run_id)
        else:
            if persisted is None:
                self._active_slots.pop(run_id, None)
                return
        await self._schedule_finish(run_id, "failed", "START_FAILED", "任务启动失败，请稍后重试。")

    def _on_task_done(self, run_id: str, task: asyncio.Task) -> None:
        # A task cancelled before its first step never reaches the coroutine's finally.
        if task.cancelled() and run_id in self._active_slots:
            self._schedule_finish(run_id, "cancelled", "CANCELLED", "任务已被用户主动中止。")

    def _schedule_finish(
        self, run_id: str, final_status: str, error_code: Optional[str], error_safe: Optional[str],
        error_detail: Optional[str] = None, new_version_num: Optional[int] = None,
    ) -> asyncio.Task:
        slot = self._active_slots[run_id]
        if slot.cleanup is None:
            slot.cleanup = asyncio.get_running_loop().create_task(
                self._finish_run(slot, run_id, final_status, error_code, error_safe, error_detail, new_version_num)
            )
        return slot.cleanup

    FINISH_BACKOFF = (0.05, 0.15)

    async def _finish_run(
        self, slot: _RunSlot, run_id: str, final_status: str, error_code: Optional[str],
        error_safe: Optional[str], error_detail: Optional[str], new_version_num: Optional[int],
    ) -> None:
        try:
            for attempt in range(len(self.FINISH_BACKOFF) + 1):
                try:
                    await self._persist_finish(
                        slot, run_id, final_status, error_code, error_safe, error_detail, new_version_num
                    )
                    break
                except Exception:
                    if attempt == len(self.FINISH_BACKOFF):
                        logger.exception("Run %s pending restart recovery", run_id)
                        raise
                    await asyncio.sleep(self.FINISH_BACKOFF[attempt])
            self.bus.publish(run_id, {
                "event": "done",
                "data": {
                    "run_id": run_id, "status": final_status,
                    "result_version": new_version_num, "error_message_safe": error_safe,
                },
            })
        finally:
            self._active_slots.pop(run_id, None)
            self._tasks.pop(run_id, None)
            self._seq_counters.pop(run_id, None)
            self._seq_locks.pop(run_id, None)
            self.bus.publish(run_id, None)

    async def _persist_finish(
        self, slot: _RunSlot, run_id: str, final_status: str, error_code: Optional[str],
        error_safe: Optional[str], error_detail: Optional[str], new_version_num: Optional[int],
    ) -> None:
        now = utcnow()
        async with async_session_factory() as db:
            await db.execute(
                update(Run)
                .where(Run.id == run_id)
                .values(
                    status=final_status,
                    result_version=new_version_num,
                    error_code=error_code,
                    error_message_safe=error_safe,
                    error_detail_safe=error_detail,
                    finished_at=now,
                )
            )
            await db.execute(
                update(ProjectPage)
                .where(ProjectPage.id == slot.page_id, ProjectPage.active_run_id == run_id)
                .values(
                    is_running=False,
                    active_run_id=None,
                    updated_at=now,
                )
            )
            if slot.is_primary_screen:
                await db.execute(
                    update(Project)
                    .where(Project.id == slot.project_id, Project.active_run_id == run_id)
                    .values(
                        is_running=False,
                        active_run_id=None,
                        updated_at=now,
                    )
                )
            if slot.mastergo_bundle_id and final_status != "success":
                await db.execute(
                    update(MasterGoBundle)
                    .where(
                        MasterGoBundle.id == slot.mastergo_bundle_id,
                        MasterGoBundle.state == "GENERATING",
                    )
                    .values(state="READY", updated_at=now)
                )
            await db.commit()

    async def cancel_run(self, db: AsyncSession, user_ldap: str, run_id: str) -> bool:
        run = await db.get(Run, run_id)
        if not run or run.user_ldap != user_ldap:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="任务不存在或无权限操作")
        task = self._tasks.get(run_id)
        slot = self._active_slots.get(run_id)
        if task and not task.done() and slot and slot.cleanup is None and not task.cancelling():
            task.cancel()
            return True
        return False

    async def _execute_run_background(
        self,
        *,
        run_id: str,
        project_id: str,
        user_ldap: str,
        prompt: str,
        baseline_version: int,
        build_baseline_version: Optional[int] = None,
        session_id: Optional[str],
        pending_revert_note: Optional[str],
        elem_dicts: list[dict],
        engine_type: str,
        protocol: str,
        model_name: str,
        gateway_url: str,
        api_key: str,
        allowed_tools: str,
        supports_vision: bool,
        max_tokens: int,
        timeout_seconds: int,
        temperature: Optional[float],
        mode: str,
        viewport_width: int,
        viewport_height: int,
        profile_id: str = "",
        plugin_dir=None,
        profile_skill_prompt: str = "",
        reference_image_hash: Optional[str] = None,
        reference_images: Optional[list[dict]] = None,
        harness_opts: Optional[dict] = None,
        target_components: Optional[list[dict]] = None,
        page_id: Optional[str] = None,
        page_type: str = "screen",
        is_primary_screen: bool = True,
        source_page_specs: Optional[list[dict]] = None,
        mastergo_bundle_id: Optional[str] = None,
        v0_rsi_max_rounds: int = DEFAULT_RSI_ROUNDS,
        v0_rsi_target_score: int = DEFAULT_FIDELITY_TARGET,
        critic_gateway_url: str = "",
        critic_api_key: str = "",
        critic_model: str = "",
        critic_protocol: str = "openai",
        assembly: bool = False,
        assembly_plan_id: str | None = None,
    ) -> None:
        self._seq_counters[run_id] = 0
        self._seq_locks[run_id] = asyncio.Lock()
        logger.info(
            "Run started: run_id=%s project_id=%s page_id=%s mode=%s model=%s",
            run_id, project_id, page_id, mode, model_name,
        )

        execution = _RunExecution(
            manager=self,
            run_id=run_id,
            project_id=project_id,
            user_ldap=user_ldap,
            prompt=prompt,
            baseline_version=baseline_version,
            build_baseline_version=build_baseline_version,
            session_id=session_id,
            pending_revert_note=pending_revert_note,
            elem_dicts=elem_dicts,
            engine_type=engine_type,
            protocol=protocol,
            model_name=model_name,
            gateway_url=gateway_url,
            api_key=api_key,
            allowed_tools=allowed_tools,
            supports_vision=supports_vision,
            max_tokens=max_tokens,
            timeout_seconds=timeout_seconds,
            temperature=temperature,
            mode=mode,
            viewport_width=viewport_width,
            viewport_height=viewport_height,
            profile_id=profile_id,
            plugin_dir=plugin_dir,
            profile_skill_prompt=profile_skill_prompt,
            reference_image_hash=reference_image_hash,
            reference_images=reference_images,
            harness_opts=harness_opts,
            target_components=target_components,
            page_id=page_id,
            page_type=page_type,
            is_primary_screen=is_primary_screen,
            source_page_specs=source_page_specs,
            mastergo_bundle_id=mastergo_bundle_id,
            v0_rsi_max_rounds=v0_rsi_max_rounds,
            v0_rsi_target_score=v0_rsi_target_score,
            critic_gateway_url=critic_gateway_url,
            critic_api_key=critic_api_key,
            critic_model=critic_model,
            critic_protocol=critic_protocol,
        )
        execution.assembly = assembly
        execution.assembly_plan_id = assembly_plan_id
        execution.new_session_id = session_id
        try:
            await execution.prepare_workspace()
            if assembly:
                await execution.run_assembly()
            elif should_run_visual_rsi(execution.ctx, v0_rsi_max_rounds):
                await _VisualRefinement(execution).run_rounds()
            else:
                await execution.run_and_validate()

            if not assembly:
                if execution.joint_enabled:
                    await execution.attach_interactions()
                await execution.check_logic_anchors()
            try:
                await execution.commit_version()
                await execution.announce_version()
            except (Exception, asyncio.CancelledError):
                if execution.final_status != "success":
                    raise
                logger.exception("Version cleanup or announcement failed after commit: run_id=%s", run_id)

        except asyncio.TimeoutError:
            execution.final_status = "timeout"
            execution.failure_category = FailureCategory.TIMEOUT.value
            execution.error_code = "AGENT_TIMEOUT"
            execution.error_safe = f"AI 任务已超过 {execution.timeout_seconds} 秒硬超时限制，进程已强杀并自动还原上一版本 V{execution.baseline_version}。"
            execution.error_detail = f"TimeoutError: exceeded {execution.timeout_seconds}s hard timeout."
            await execution.emit("validate", "error", "任务超时强杀，已自动还原上一版", execution.error_safe, 0)
            await execution.restore_baseline()

        except asyncio.CancelledError:
            execution.final_status = "cancelled"
            execution.error_code = "CANCELLED"
            execution.error_safe = f"任务已被用户主动中止，上一版本 V{execution.baseline_version} 已完好保留。"
            execution.error_detail = "Cancelled by user."
            await execution.emit("validate", "error", "任务已中止，上一版本完好保留", execution.error_safe, 0)
            await execution.restore_baseline()

        except Exception as exc:
            execution.final_status = "failed"
            execution.error_safe = humanize_error(exc)
            if isinstance(exc, CodexRunError):
                execution.failure_category = exc.failure_category.value
                if exc.failure_category == FailureCategory.RATE_LIMIT:
                    execution.error_code = "CONCURRENCY_LIMIT"
                    execution.error_safe = humanize_error("HTTP 429 rate limit")
                else:
                    execution.error_code = exc.failure_category.name
            elif execution.error_code != "ARTIFACT_INVALID" and "并发数已达上限" in execution.error_safe:
                execution.error_code = "CONCURRENCY_LIMIT"
            else:
                execution.error_code = execution.error_code or "GATEWAY_ERROR"
            execution.error_detail = sanitize_text(f"{type(exc).__name__}: {exc}", max_len=2000)
            logger.exception(
                "Run failed: run_id=%s project_id=%s page_id=%s code=%s error=%s",
                execution.run_id, execution.project_id, execution.page_id, execution.error_code, execution.error_safe,
            )
            await execution.emit("validate", "error", "任务执行失败，已自动回滚至上一版", execution.error_safe, 0)
            try:
                await execution.restore_baseline()
            except Exception:
                logger.exception("Run rollback failed: run_id=%s project_id=%s", execution.run_id, execution.project_id)

        finally:
            try:
                await execution.finish()
            finally:
                if execution.trusted_dir:
                    execution.trusted_dir.cleanup()

    async def stream_events(self, run_id: str, after_seq: int = 0) -> AsyncIterator[dict]:
        """
        SSE Event Generator with guaranteed gapless `afterSeq` replay + live tailing:
        1. Subscribe to live bus FIRST (so no events between DB read and subscribe are ever missed).
        2. Read persisted `run_events` with `seq > after_seq` from DB and yield them.
        3. If run is already terminal, emit final `done` event and exit cleanly.
        4. Otherwise yield live events deduplicated by `seq > last_sent_seq` until `None` sentinel.
        """
        queue = self.bus.subscribe(run_id)
        last_sent_seq = after_seq
        try:
            async with async_session_factory() as db:
                run = await db.get(Run, run_id)
                if run:
                    rows = await db.execute(
                        select(RunEvent.seq, RunEvent.payload_json)
                        .where(RunEvent.run_id == run_id, RunEvent.seq > after_seq)
                        .order_by(RunEvent.seq.asc())
                    )

            if not run:
                yield {"event": "error", "data": json.dumps({"detail": "任务不存在"}, ensure_ascii=False)}
                return
            for row in rows:
                last_sent_seq = max(last_sent_seq, row.seq)
                yield {"event": "trace", "data": row.payload_json}

            if run.status != "running":
                yield {
                    "event": "done",
                    "data": json.dumps(
                        {
                            "run_id": run.id,
                            "status": run.status,
                            "result_version": run.result_version,
                            "error_message_safe": run.error_message_safe,
                        },
                        ensure_ascii=False,
                    ),
                }
                return

            # Stream live updates with periodic heartbeat to keep proxies/browsers alive
            while True:
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=15.0)
                except asyncio.TimeoutError:
                    yield {"event": "ping", "data": json.dumps({"ts": datetime.now(timezone.utc).isoformat()})}
                    continue

                if msg is None:
                    break

                ev_type = msg["event"]
                ev_data = msg["data"]
                if ev_type == "trace":
                    seq = int(ev_data.get("seq", 0))
                    if seq <= last_sent_seq:
                        continue
                    last_sent_seq = seq
                yield {"event": ev_type, "data": json.dumps(ev_data, ensure_ascii=False)}
        finally:
            self.bus.unsubscribe(run_id, queue)



@dataclass(kw_only=True, repr=False)
class _RunRequest:
    """Per-request inputs. MasterGo and reference resolution normalize these before admission."""

    user_ldap: str
    project_id: str
    prompt: str
    element_ids: list[str]
    mode: str
    viewport_width: int
    viewport_height: int
    base_version: Optional[int]
    auto_match_elements: bool
    profile_id: Optional[str]
    private_assets: Optional[list[dict]]
    reference_image_hash: Optional[str]
    reference_image_hashes: Optional[list[str]]
    reference_designs: Optional[list[dict]]
    allow_deleted_design_versions: bool
    target_components: Optional[list[dict]]
    page_id: Optional[str]
    source_page_ids: Optional[list[str]]
    mastergo_bundle_id: Optional[str]
    shared_placements: Optional[list[dict]]

    async def resolve_pages(self, db: AsyncSession) -> tuple[ProjectPage, list[ProjectPage], bool]:
        # Verify project ownership & resolve target ProjectPage
        proj = await db.get(Project, self.project_id)
        if not proj or proj.owner_ldap != self.user_ldap:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="项目不存在或无访问权限")

        pages_res = await db.execute(
            select(ProjectPage)
            .where(ProjectPage.project_id == self.project_id)
            .order_by(ProjectPage.sort_order.asc(), ProjectPage.created_at.asc())
        )
        all_pages = list(pages_res.scalars().all())
        if not all_pages:
            default_screen = ProjectPage(
                project_id=self.project_id,
                name="页面 1",
                slug="page_1",
                page_type="screen",
                sort_order=0,
                session_id=proj.session_id,
                current_version=proj.current_version,
                baseline_version=proj.baseline_version,
                pending_revert_note=proj.pending_revert_note,
            )
            flow_page = ProjectPage(
                project_id=self.project_id,
                name="联调原型",
                slug="flow",
                page_type="flow",
                sort_order=9999,
            )
            db.add(default_screen)
            db.add(flow_page)
            await db.flush()
            all_pages = [default_screen, flow_page]

        screen_pages = [pg for pg in all_pages if pg.page_type == "screen"]
        primary_screen_id = screen_pages[0].id if screen_pages else all_pages[0].id
        if self.page_id:
            target_page = next((pg for pg in all_pages if pg.id == self.page_id), None)
            if not target_page:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="页面不存在或不属于当前项目")
        else:
            target_page = screen_pages[0] if screen_pages else all_pages[0]
        is_primary_screen = target_page.id == primary_screen_id
        return target_page, screen_pages, is_primary_screen

    async def apply_mastergo(self, db: AsyncSession, target_page: ProjectPage) -> Optional[str]:
        clean_mg_bundle_id = (self.mastergo_bundle_id or "").strip() or None
        mg_bundle: Optional[MasterGoBundle] = None
        if clean_mg_bundle_id:
            # Conflict matrix (422)
            if self.mode in ("revise", "redesign"):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="MasterGo 快照仅支持首次生成 V1，不支持 revise 或 redesign 模式。",
                )
            if self.base_version is not None and self.base_version > 0:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="MasterGo 快照不允许指定非零 base_version。",
                )
            if self.source_page_ids:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="MasterGo 快照不允许同时传入 source_page_ids。",
                )
            if self.target_components:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="MasterGo 快照不允许同时传入 target_components。",
                )
            if self.shared_placements:
                raise HTTPException(status_code=422, detail="MasterGo 快照不能同时使用 PNG 共享图元位置。")
            if (
                self.reference_designs
                or self.reference_image_hash
                or self.reference_image_hashes
                or self.element_ids
                or self.private_assets
            ):
                raise HTTPException(status_code=422, detail="MasterGo 快照不能同时挂载参考图、图元或私有素材。")

            # Page admission (409)
            if (
                target_page.page_type != "screen"
                or target_page.current_version != 0
                or target_page.baseline_version != 0
            ):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="MasterGo 快照仅允许在空白普通页面（screen）首次生成 V1。",
                )

            mg_bundle = await db.get(MasterGoBundle, clean_mg_bundle_id)
            if (
                not mg_bundle
                or mg_bundle.project_id != self.project_id
                or mg_bundle.page_id != target_page.id
                or mg_bundle.user_ldap != self.user_ldap
            ):
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="MasterGo 设计快照不存在或不属于当前页面/用户。",
                )
            now_utc = utcnow()
            exp = mg_bundle.expires_at
            if exp is not None and exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            if mg_bundle.state != "READY" or (exp is not None and exp < now_utc):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"MasterGo 设计快照当前状态不可用于生成（state={mg_bundle.state}），请重新导入。",
                )

            # Server-side authority
            if self.mode == "auto":
                self.mode = "create"
            self.auto_match_elements = False
            self.viewport_width = mg_bundle.canvas_width
            self.viewport_height = mg_bundle.canvas_height
            self.reference_image_hash = mg_bundle.reference_image_hash
        return clean_mg_bundle_id

    def normalize_references(
        self, target_page: ProjectPage, clean_mg_bundle_id: Optional[str], build_baseline: int
    ) -> list[dict]:
        # Build unified ordered reference list (library + temp mixed ordering preserved!)
        ordered_raw_refs: list[dict] = []
        seen_ref_hashes: set[str] = set()
        seen_versions: set[str] = set()
        for rd in self.reference_designs or []:
            h = str(rd.get("image_hash") or "").strip().lower()
            version_id = str(rd.get("design_version_id") or "").strip() or None
            source = rd.get("source", "temp")
            if not h or source not in ("library", "temp"):
                raise HTTPException(status_code=422, detail="参考图来源或图片 Hash 无效")
            if source == "library" and not version_id:
                raise HTTPException(status_code=422, detail="共享设计稿必须指定 design_version_id")
            if source == "temp" and version_id:
                raise HTTPException(status_code=422, detail="临时参考图不能指定共享设计稿版本")
            if h in seen_ref_hashes or version_id in seen_versions:
                if self.allow_deleted_design_versions:
                    continue
                raise HTTPException(status_code=422, detail="不能重复挂载相同图片或设计稿版本")
            seen_ref_hashes.add(h)
            if version_id:
                seen_versions.add(version_id)
            ordered_raw_refs.append(
                {
                    "source": source,
                    "image_hash": h,
                    "design_version_id": version_id,
                    "name": str(rd.get("name") or "").strip()[:120] or None,
                }
            )
        # Backwards compatibility for legacy single-hash / hashes-list callers
        if not ordered_raw_refs:
            # Old clients also mirror the first list item in the singular field.
            legacy_list = [h.strip().lower() for h in self.reference_image_hashes or [] if h.strip()]
            if not self.allow_deleted_design_versions and len(legacy_list) != len(set(legacy_list)):
                raise HTTPException(status_code=422, detail="不能重复挂载相同图片")
            for legacy_h in [self.reference_image_hash, *legacy_list]:
                h = (legacy_h or "").strip().lower()
                if h and h not in seen_ref_hashes:
                    seen_ref_hashes.add(h)
                    ordered_raw_refs.append(
                        {"source": "temp", "image_hash": h, "design_version_id": None, "name": None}
                    )

        if target_page.page_type == "flow" and ordered_raw_refs:
            raise HTTPException(status_code=400, detail="联调原型只接受已生成的源页面，请先在单页中使用设计稿。")
        if target_page.page_type != "flow" and self.source_page_ids:
            raise HTTPException(status_code=400, detail="请在「联调原型」中组合源页面。")

        self.reference_image_hash = ordered_raw_refs[0]["image_hash"] if ordered_raw_refs else None
        if self.shared_placements and not self.reference_image_hash:
            raise HTTPException(status_code=400, detail="共享图元位置必须关联单页设计稿")
        if (
            not clean_mg_bundle_id
            and not self.allow_deleted_design_versions
            and target_page.page_type == "screen"
            and build_baseline == 0
            and (self.reference_image_hash or self.private_assets)
        ):
            self.viewport_width, self.viewport_height = 1920, 1200

        if self.mode == "redesign":
            if target_page.page_type != "screen" or target_page.current_version != 1:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="从零重构仅在页面只有有效 V1 时可用；生成 V2 或更高版本后将无法再次启动。",
                )
        return ordered_raw_refs

    async def resolve_designs(
        self, db: AsyncSession, target_page: ProjectPage, ordered_raw_refs: list[dict]
    ) -> list[dict]:
        resolved_reference_images: list[dict] = []
        for idx, ref_in in enumerate(ordered_raw_refs, start=1):
            rh = ref_in["image_hash"]
            design_asset_id: Optional[str] = None
            design_version_id: Optional[str] = ref_in.get("design_version_id")
            design_version_num: Optional[int] = None
            design_name: Optional[str] = ref_in.get("name")
            version_label: Optional[str] = None

            if design_version_id:
                row = await get_library_version(db, design_version_id, historical=self.allow_deleted_design_versions)
                if not row:
                    raise HTTPException(status_code=422, detail="所选共享设计稿版本不存在或已删除")
                dver, dasset = row
                if dver.image_hash != rh:
                    raise HTTPException(status_code=422, detail="设计稿版本与图片 Hash 不匹配")
                design_asset_id = dasset.id
                if not self.allow_deleted_design_versions or not design_name:
                    design_name = dasset.name
                design_version_num = dver.version_num
                version_label = dver.version_label or ""

            source = ref_in["source"]
            if self.allow_deleted_design_versions and source == "temp":
                # Old snapshots may predate source metadata.
                source = None
            try:
                reference_source = resolve_reference_design_path(self.user_ldap, self.project_id, rh, source=source)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail="设计稿原图 Hash 无效") from exc
            if not reference_source.is_file():
                raise HTTPException(
                    status_code=422 if self.reference_designs else 400, detail="设计稿原图文件不存在，请重新挂载"
                )
            if source is None:
                private = get_nas_deconstruct_asset_path(self.user_ldap, self.project_id, "sources", rh)
                source = "temp" if reference_source == private else "library"

            if not design_name:
                legacy_name = await db.scalar(
                    select(ProjectDesign.name)
                    .where(
                        ProjectDesign.page_id == target_page.id,
                        ProjectDesign.image_hash == rh,
                    )
                    .limit(1)
                )
                design_name = legacy_name or (f"设计稿 {idx}" if len(ordered_raw_refs) > 1 else "设计稿原图")

            ref_img_url = (
                f"/api/design-library/assets/{rh}.png"
                if source == "library"
                else f"/api/projects/{self.project_id}/deconstruct/assets/sources/{rh}.png"
            )
            resolved_reference_images.append(
                {
                    "image_hash": rh,
                    "name": design_name,
                    "source": source,
                    "image_url": ref_img_url,
                    "design_asset_id": design_asset_id,
                    "design_version_id": design_version_id,
                    "design_version_num": design_version_num,
                    "design_name": design_name,
                    "version_label": version_label,
                }
            )
        return resolved_reference_images

    def flow_sources(self, target_page: ProjectPage, screen_pages: list[ProjectPage]) -> tuple[list[str], list[dict]]:
        # Validate flow source_page_ids if provided
        clean_source_page_ids: list[str] = []
        source_page_specs: list[dict] = []
        if target_page.page_type == "flow" and self.source_page_ids:
            by_pid = {pg.id: pg for pg in screen_pages}
            seen_sp: set[str] = set()
            for sp_id in self.source_page_ids:
                sid = (sp_id or "").strip()
                if not sid or sid in seen_sp:
                    continue
                sp = by_pid.get(sid)
                if not sp:
                    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="所选源页面不存在或不是单页")
                if sp.current_version < 1:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"源页面「{sp.name}」尚未生成版本，请先在该单页中生成 V1",
                    )
                seen_sp.add(sid)
                clean_source_page_ids.append(sid)
                source_page_specs.append(
                    {
                        "page_id": sp.id,
                        "name": sp.name,
                        "slug": sp.slug,
                        "version_num": sp.current_version,
                    }
                )
        return clean_source_page_ids, source_page_specs

    async def resolve_credentials(self, db: AsyncSession) -> tuple[Optional[UserSetting], str]:
        return await resolve_run_credentials(db, self.user_ldap)

    def private_snapshots(self) -> list[dict]:
        raw_private = list(self.private_assets or [])

        validated_private: list[dict] = []
        for idx, pa in enumerate(raw_private):
            crop_hash = str(pa.get("crop_hash") or "").strip().lower()
            try:
                crop_path = get_nas_deconstruct_asset_path(self.user_ldap, self.project_id, "crops", crop_hash)
            except ValueError as exc:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="非法的私有图元裁片 Hash") from exc
            if not crop_path.exists():
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST, detail="部分私有图元裁片文件不存在，请重新裁切"
                )
            app_desc = str(pa.get("appearance_desc") or "").strip()
            eff_desc = str(pa.get("effect_desc") or "").strip()
            int_desc = str(pa.get("interaction_desc") or "").strip()
            desc_parts = [p for p in [app_desc, eff_desc, int_desc] if p]
            raw_pa_kind = str(pa.get("element_kind") or "").strip().lower()
            if raw_pa_kind not in ("control", "texture"):
                kind_sidecar = crop_path.with_suffix(".kind")
                if kind_sidecar.exists():
                    try:
                        raw_pa_kind = kind_sidecar.read_text(encoding="utf-8").strip().lower()
                    except Exception:
                        raw_pa_kind = ""
            eff_pa_kind = "texture" if raw_pa_kind == "texture" else "control"
            validated_private.append(
                {
                    "element_id": f"crop_{crop_hash[:12]}_{idx}",
                    "source": "private_crop",
                    "name": str(pa.get("name") or "拆解图元").strip()[:60],
                    "category": str(pa.get("category") or "设计稿拆解").strip()[:48],
                    "description": "；".join(desc_parts) if desc_parts else str(pa.get("name") or "拆解图元"),
                    "appearance_desc": app_desc,
                    "effect_desc": eff_desc,
                    "interaction_desc": int_desc,
                    "base_width": pa.get("base_width"),
                    "base_height": pa.get("base_height"),
                    "bbox_rel": pa.get("bbox_rel"),
                    "element_kind": eff_pa_kind,
                    "image_hash": crop_hash,
                    "image_url": f"/api/projects/{self.project_id}/deconstruct/assets/crops/{crop_hash}.png",
                    "auto_matched": False,
                }
            )
        return validated_private

    async def shared_snapshots(
        self, db: AsyncSession, manager: ConcurrentRunManager, validated_private: list[dict]
    ) -> tuple[list[SharedElement], list[dict]]:
        selected_elements: list[SharedElement] = []
        was_auto_matched = False
        if self.element_ids:
            res = await db.execute(
                select(SharedElement).where(
                    SharedElement.id.in_(self.element_ids),
                    SharedElement.is_deleted == False,  # noqa: E712
                )
            )
            by_id = {e.id: e for e in res.scalars().all()}
            for eid in dict.fromkeys(self.element_ids):
                if eid in by_id:
                    selected_elements.append(by_id[eid])
        elif self.auto_match_elements and not validated_private:
            res = await db.execute(
                select(SharedElement).where(SharedElement.is_deleted == False)  # noqa: E712
            )
            matched = manager._auto_match_elements(self.prompt, list(res.scalars().all()), max_pick=3)
            if matched:
                selected_elements = matched
                was_auto_matched = True

        # Load per-project kind overrides saved during deconstruct finalize-kinds (never mutates shared library)
        kind_overrides: dict[str, str] = {}
        try:
            crops_dir = get_nas_deconstruct_asset_path(self.user_ldap, self.project_id, "crops", "0" * 64).parent
            override_file = crops_dir.parent / "kind_overrides.json"
            if override_file.exists():
                loaded_ov = json.loads(override_file.read_text(encoding="utf-8"))
                if isinstance(loaded_ov, dict):
                    kind_overrides = {
                        str(k): ("texture" if str(v).lower() == "texture" else "control") for k, v in loaded_ov.items()
                    }
        except Exception:
            kind_overrides = {}

        shared_snapshots = [
            {
                "element_id": e.id,
                "source": "shared",
                "name": e.name,
                "category": e.category,
                "description": e.purpose or e.description,
                "appearance_desc": getattr(e, "appearance_desc", None),
                "effect_desc": getattr(e, "effect_desc", None),
                "interaction_desc": getattr(e, "interaction_desc", None),
                "base_width": getattr(e, "base_width", None),
                "base_height": getattr(e, "base_height", None),
                "element_kind": (
                    kind_overrides.get(e.id)
                    or (
                        getattr(e, "element_kind", None)
                        if getattr(e, "element_kind", None) in ("control", "texture")
                        else "control"
                    )
                ),
                "image_hash": e.image_hash,
                "file_ext": "svg" if str(getattr(e, "nas_image_path", "") or "").lower().endswith(".svg") else "png",
                "image_url": (
                    f"/api/elements/assets/{e.image_hash}.svg"
                    if str(getattr(e, "nas_image_path", "") or "").lower().endswith(".svg")
                    else f"/api/elements/assets/{e.image_hash}.png"
                ),
                "auto_matched": was_auto_matched,
            }
            for e in selected_elements
        ]
        if self.shared_placements:
            # File IDs stay unique. Preserve the canvas order, geometry and kind of each use.
            by_asset = {s["element_id"]: s for s in shared_snapshots}
            placed = set()
            instances = set()
            expanded = []
            for p in self.shared_placements:
                eid, iid = p["element_id"], p["instance_id"]
                if eid not in by_asset or eid not in self.element_ids:
                    raise HTTPException(status_code=400, detail="共享图元已失效或未挂载，请重新选择")
                if iid in instances:
                    raise HTTPException(status_code=400, detail="设计稿图元实例 ID 重复")
                instances.add(iid)
                placed.add(eid)
                expanded.append(
                    {
                        **by_asset[eid],
                        "instance_id": iid,
                        # Per-instance composition may differ across screens sharing one file.
                        **{
                            field: p[field].strip()
                            for field in ("appearance_desc", "effect_desc", "interaction_desc")
                            if (p.get(field) or "").strip()
                        },
                        "bbox_rel": p["bbox_rel"],
                        "element_kind": p["element_kind"],
                    }
                )
            shared_snapshots = expanded + [s for s in shared_snapshots if s["element_id"] not in placed]
        return selected_elements, shared_snapshots

    def persisted_snapshots(
        self,
        all_snapshots: list[dict],
        resolved_reference_images: list[dict],
        target_page: ProjectPage,
        build_baseline: int,
    ) -> list[dict]:
        target_snapshots = [
            {
                "element_id": f"target_{tc.get('pf_id') or idx}",
                "source": "canvas_target",
                "name": str(tc.get("component_name") or tc.get("pf_id") or f"对象{idx}").strip()[:60],
                "category": str(tc.get("tag") or "画布对象").strip()[:32],
                "description": str(tc.get("text_preview") or "").strip()[:200],
                "image_hash": "",
                "image_url": "",
                "auto_matched": False,
                "base_width": tc.get("width"),
                "base_height": tc.get("height"),
                "x": tc.get("x"),
                "y": tc.get("y"),
            }
            for idx, tc in enumerate(self.target_components or [], start=1)
        ]
        persisted_snapshots = all_snapshots + target_snapshots
        if resolved_reference_images and target_page.page_type != "flow":
            ref_snaps = []
            for r_info in resolved_reference_images:
                rh = r_info["image_hash"]
                ref_snaps.append(
                    {
                        "element_id": f"reference_{rh[:12]}",
                        "source": "reference_design",
                        "viewport_width": self.viewport_width,
                        "viewport_height": self.viewport_height,
                        "name": r_info.get("name") or "设计稿原图",
                        "category": "设计稿参考",
                        "description": (
                            "本次增量分支融入的参考设计稿（仅作 Read 视觉参考）。"
                            if build_baseline > 0
                            else "本次重建的唯一视觉标准；已挂载到 CC 构建上下文并供 Read 查看。"
                        ),
                        "image_hash": rh,
                        "image_url": r_info.get("image_url")
                        or f"/api/projects/{self.project_id}/deconstruct/assets/sources/{rh}.png",
                        "auto_matched": False,
                        "design_asset_id": r_info.get("design_asset_id"),
                        "design_version_id": r_info.get("design_version_id"),
                        "design_version_num": r_info.get("design_version_num"),
                        "design_name": r_info.get("design_name"),
                        "version_label": r_info.get("version_label"),
                    }
                )
            persisted_snapshots = ref_snaps + persisted_snapshots
        return persisted_snapshots

    async def claim_page(
        self,
        db: AsyncSession,
        run: Run,
        target_page: ProjectPage,
        clean_mg_bundle_id: Optional[str],
        is_primary_screen: bool,
    ) -> None:
        lock_conditions = [
            ProjectPage.id == target_page.id,
            ProjectPage.is_running == False,  # noqa: E712
        ]
        if clean_mg_bundle_id:
            lock_conditions.extend(
                [
                    ProjectPage.page_type == "screen",
                    ProjectPage.current_version == 0,
                    ProjectPage.baseline_version == 0,
                ]
            )
        lock_stmt = (
            update(ProjectPage)
            .where(*lock_conditions)
            .values(
                is_running=True,
                active_run_id=run.id,
                updated_at=utcnow(),
            )
        )
        lock_result = await db.execute(lock_stmt)
        if lock_result.rowcount == 0:
            await db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="当前页面已有 AI 任务正在运行中或已生成版本，禁止重复提交。",
            )
        if clean_mg_bundle_id:
            mg_cas = await db.execute(
                update(MasterGoBundle)
                .where(
                    MasterGoBundle.id == clean_mg_bundle_id,
                    MasterGoBundle.project_id == self.project_id,
                    MasterGoBundle.page_id == target_page.id,
                    MasterGoBundle.user_ldap == self.user_ldap,
                    MasterGoBundle.state == "READY",
                )
                .values(state="GENERATING", updated_at=utcnow())
            )
            if mg_cas.rowcount == 0:
                await db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="MasterGo 快照已被并发占用或失效，请勿重复提交。",
                )
        if is_primary_screen:
            await db.execute(
                update(Project)
                .where(Project.id == self.project_id)
                .values(is_running=True, active_run_id=run.id, updated_at=utcnow())
            )

    def dispatch(
        self,
        manager: ConcurrentRunManager,
        run: Run,
        target_page: ProjectPage,
        is_primary_screen: bool,
        source_page_specs: list[dict],
        effective_baseline: int,
        build_baseline: int,
        all_snapshots: list[dict],
        resolved_reference_images: list[dict],
        clean_mg_bundle_id: Optional[str],
        user_setting: Optional[UserSetting],
        resolved_api_key: str,
    ) -> None:
        # Prepare runtime snapshot parameters: per-user BYOK settings override root .env defaults
        engine_type = "codex_cli"
        gateway_url = (
            clean_gateway_url(user_setting.gateway_base_url if user_setting else None) or settings.llm_gateway_base_url
        )
        if run.run_kind == "assembly":
            gateway_url = gateway_url.rstrip("/").removesuffix("/responses").removesuffix("/chat/completions")
        temperature: Optional[float] = 0.4
        harness = parse_harness(user_setting.harness_json if user_setting else None)
        critic_model, critic_key, critic_gateway = "", "", ""
        if not clean_mg_bundle_id and not build_baseline and harness.gen_v0_rsi_max_rounds and (
            self.reference_image_hash or resolved_reference_images
            or any(item.get("source") == "private_crop" for item in all_snapshots)
        ):
            critic_model, critic_key, critic_gateway = resolve_deconstruct(user_setting, harness, resolved_api_key)
        protocol = "openai-responses"
        preferred = user_setting.preferred_model if user_setting else None
        model_name = (preferred or "").strip() or settings.codex_model_id
        allowed_tools = ""
        max_tokens = 32768
        timeout_seconds = settings.run_timeout_seconds
        harness_opts = {
            "file_layout": harness.gen_file_layout,
            "early_stop": harness.gen_early_stop,
            "extra_prompt": harness.gen_extra_prompt,
        }

        elem_dicts = [
            {
                "element_id": item["element_id"],
                "instance_id": item.get("instance_id"),
                "element_kind": item.get("element_kind"),
                "source": item.get("source", "shared"),
                "name": item["name"],
                "category": item.get("category", "通用控件"),
                "description": item.get("description", ""),
                "appearance_desc": item.get("appearance_desc"),
                "effect_desc": item.get("effect_desc"),
                "interaction_desc": item.get("interaction_desc"),
                "base_width": item.get("base_width"),
                "base_height": item.get("base_height"),
                "bbox_rel": item.get("bbox_rel"),
                "image_hash": item["image_hash"],
            }
            for item in all_snapshots
        ]

        # Focus revert note when branching from an older version Vk < current_version
        revert_note = target_page.pending_revert_note
        if effective_baseline < target_page.current_version and effective_baseline > 0 and not revert_note:
            revert_note = (
                f"用户已将工作区代码回退至 V{effective_baseline}，之前更新版本中的修改已撤销，"
                f"请以当前磁盘中的最新代码作为唯一事实基准继续执行本次修改。"
            )

        task = asyncio.create_task(
            manager._execute_run_background(
                run_id=run.id,
                assembly=target_page.origin_kind == "assembly" or run.run_kind == "assembly",
                assembly_plan_id=run.assembly_plan_id,
                project_id=self.project_id,
                user_ldap=self.user_ldap,
                prompt=run.prompt,
                page_id=target_page.id,
                page_type=target_page.page_type,
                is_primary_screen=is_primary_screen,
                source_page_specs=source_page_specs,
                baseline_version=effective_baseline,
                build_baseline_version=build_baseline,
                session_id=target_page.session_id,
                pending_revert_note=revert_note,
                elem_dicts=elem_dicts,
                reference_image_hash=self.reference_image_hash,
                reference_images=resolved_reference_images,
                engine_type=engine_type,
                protocol=protocol,
                model_name=model_name,
                gateway_url=gateway_url,
                api_key=resolved_api_key,
                allowed_tools=allowed_tools,
                supports_vision=True,
                max_tokens=max_tokens,
                timeout_seconds=timeout_seconds,
                temperature=temperature,
                mode=self.mode,
                viewport_width=self.viewport_width,
                viewport_height=self.viewport_height,
                profile_id="",
                plugin_dir=None,
                profile_skill_prompt="",
                harness_opts=harness_opts,
                target_components=list(self.target_components or []),
                mastergo_bundle_id=clean_mg_bundle_id,
                v0_rsi_max_rounds=harness.gen_v0_rsi_max_rounds,
                v0_rsi_target_score=harness.gen_v0_rsi_target_score,
                critic_gateway_url=critic_gateway,
                critic_api_key=critic_key,
                critic_model=critic_model,
            ),
            name=f"proto-run-{run.id}",
        )
        run_id = run.id
        manager._tasks[run_id] = task
        task.add_done_callback(lambda done: manager._on_task_done(run_id, done))


@dataclass(kw_only=True, repr=False)
class _RunExecution:
    """Mutable state of one task, including partial results needed on failure."""

    manager: ConcurrentRunManager
    run_id: str
    project_id: str
    user_ldap: str
    prompt: str
    baseline_version: int
    build_baseline_version: Optional[int]
    session_id: Optional[str]
    pending_revert_note: Optional[str]
    elem_dicts: list[dict]
    engine_type: str
    protocol: str
    model_name: str
    gateway_url: str
    api_key: str
    allowed_tools: str
    supports_vision: bool
    max_tokens: int
    timeout_seconds: int
    temperature: Optional[float]
    mode: str
    viewport_width: int
    viewport_height: int
    profile_id: str
    plugin_dir: Optional[Path]
    profile_skill_prompt: str
    reference_image_hash: Optional[str]
    reference_images: Optional[list[dict]]
    harness_opts: Optional[dict]
    target_components: Optional[list[dict]]
    page_id: Optional[str]
    page_type: str
    is_primary_screen: bool
    source_page_specs: Optional[list[dict]]
    mastergo_bundle_id: Optional[str]
    v0_rsi_max_rounds: int
    v0_rsi_target_score: int
    critic_gateway_url: str
    critic_api_key: str
    critic_model: str
    critic_protocol: str

    started_at: float = field(init=False, default_factory=time.monotonic)
    preserve_sources: bool = field(init=False, default=False)
    selected_fidelity: float | None = field(init=False, default=None)
    target_reached: bool | None = field(init=False, default=None)
    failure_category: str = field(init=False, default="")
    last_assistant_summary: str = field(init=False, default="")
    rsi_stage: Optional[str] = field(init=False, default=None)
    final_status: str = field(init=False, default="failed")
    error_code: Optional[str] = field(init=False, default=None)
    error_safe: Optional[str] = field(init=False, default=None)
    error_detail: Optional[str] = field(init=False, default=None)
    committed_version_id: str = field(init=False)
    new_version_num: Optional[int] = field(init=False, default=None)
    new_session_id: Optional[str] = field(init=False, default=None)
    workdir: Optional[Path] = field(init=False, default=None)
    build_baseline: int = field(init=False)
    baseline_path: str | None = field(init=False)
    manifest: dict = field(init=False)
    ctx: PrototypeRunContext = field(init=False)
    runner: BaseAgentRunner = field(init=False)
    index_file: Path = field(init=False)
    run_t0: float = field(init=False)
    deadline: float = field(init=False)
    joint_enabled: bool = field(init=False)
    joint_summary: Callable = field(init=False)
    joint_lost: Callable = field(init=False)
    joint_history: list[dict] = field(init=False)
    selected_actions: Optional[dict] = field(init=False)
    assembly: bool = False
    assembly_plan_id: str | None = None
    trusted_dir: tempfile.TemporaryDirectory | None = None
    trusted_snapshots: list[dict] = field(default_factory=list)
    baseline_pages: dict[str, bytes] = field(default_factory=dict)
    flow_spec: AssemblyFlowSpec = field(init=False)
    validation: ValidationResult = field(init=False)
    bundled_files: list[str] = field(init=False)
    val_ms: int = field(init=False)

    async def emit(
        self,
        card_type: CardType,
        card_status: CardStatus,
        title: str,
        detail: str = "",
        duration_ms: int = 0,
    ) -> None:
        if card_type == "thinking" and (detail or title):
            self.last_assistant_summary = (detail or title)[:400]
        await self.manager._append_event(
            self.run_id, card_type, card_status, title, detail, duration_ms, rsi_stage=self.rsi_stage
        )

    async def snapshot_path(self, page_id, version_num):
        if not version_num:
            return None
        async with async_session_factory() as db:
            path = await db.scalar(select(ProjectVersion.nas_path).where(
                ProjectVersion.project_id == self.project_id,
                ProjectVersion.page_id == page_id,
                ProjectVersion.version_num == version_num,
                ProjectVersion.is_deleted.is_(False),
            ))
            if not path:
                raise FileNotFoundError(f"页面 {page_id} 的版本 V{version_num} 不存在或已删除")
            return path

    async def restore_baseline(self) -> None:
        # Cancellation may arrive after a redesign has durably switched V1.
        restore_workdir_from_version(
            self.user_ldap, self.project_id, self.baseline_version, page_id=self.page_id,
            nas_path=await self.snapshot_path(self.page_id, self.baseline_version),
        )

    async def prepare_workspace(self) -> None:
        # Sync baseline from NAS to fixed local SSD workdir + snapshot elements & flow source pages
        self.build_baseline = (
            self.baseline_version if self.build_baseline_version is None else self.build_baseline_version
        )
        self.baseline_path = await self.snapshot_path(self.page_id, self.build_baseline)
        self.workdir = sync_baseline_to_workdir(
            self.user_ldap, self.project_id, 0 if self.assembly else self.build_baseline, page_id=self.page_id, nas_path=self.baseline_path
        )
        mounted_source_pages: list[dict] = []
        inherited_asset_hashes: list[str] = []
        if self.page_type == "flow" and self.page_id:
            for spec in self.source_page_specs or []:
                spec["nas_path"] = await self.snapshot_path(spec["page_id"], spec["version_num"])
            mounted_source_pages, inherited_asset_hashes = prepare_flow_source_snapshot(
                self.user_ldap, self.project_id, self.page_id, self.source_page_specs or []
            )
        manifest_path, self.manifest = prepare_run_element_snapshot(
            self.user_ldap,
            self.project_id,
            self.run_id,
            self.elem_dicts,
            reference_image_hash=self.reference_image_hash,
            reference_images=self.reference_images,
            page_id=self.page_id,
            source_pages=mounted_source_pages or None,
            inherited_asset_hashes=inherited_asset_hashes or None,
            mastergo_bundle_id=self.mastergo_bundle_id,
            viewport_w=self.viewport_width,
            viewport_h=self.viewport_height,
            incremental=(self.build_baseline > 0),
        )
        from pathlib import Path as _Path

        user_home_dir = _Path(settings.cc_home_root) / self.user_ldap
        user_home_dir.mkdir(parents=True, exist_ok=True)

        modular_src_present = has_modular_workspace_sources(self.workdir)
        generation_mode = determine_generation_mode(self.page_type, modular_src_present)

        self.ctx = PrototypeRunContext(
            run_id=self.run_id,
            project_id=self.project_id,
            user_ldap=self.user_ldap,
            project_dir=self.workdir,
            prompt=self.prompt,
            session_id=None if self.mode == "redesign" else self.session_id,
            baseline_version=self.build_baseline,
            pending_revert_note=self.pending_revert_note,
            elements_manifest=self.manifest,
            protocol=self.protocol,
            model_name=self.model_name,
            gateway_base_url=self.gateway_url,
            api_key=self.api_key,
            allowed_tools=self.allowed_tools,
            supports_vision=self.supports_vision,
            max_tokens=self.max_tokens,
            temperature=self.temperature,
            timeout_seconds=self.timeout_seconds,
            max_steps=settings.max_agent_steps,
            mode=self.mode,
            viewport_width=self.viewport_width,
            viewport_height=self.viewport_height,
            profile_id=self.profile_id,
            plugin_dir=self.plugin_dir,
            profile_skill_prompt=self.profile_skill_prompt,
            user_home_dir=user_home_dir,
            target_components=list(self.target_components or []),
            page_id=self.page_id or "",
            page_type="flow" if self.page_type == "flow" else "screen",
            generation_mode=generation_mode,
            has_modular_src=modular_src_present,
            mastergo_bundle_id=self.mastergo_bundle_id,
            **(self.harness_opts or {}),
        )

        if self.assembly:
            await self.prepare_assembly()
        self.runner = get_agent_runner(self.engine_type)
        self.index_file = self.workdir / "index.html"
        self.run_t0 = time.monotonic()
        self.deadline = self.run_t0 + self.timeout_seconds
        self.joint_enabled = should_verify_interactions(self.ctx)
        self.joint_history = []
        self.selected_actions = None
        from app.interaction.joint_round import lost, summary

        self.joint_summary = summary
        self.joint_lost = lost

    def asset_resolver(self, h: str) -> Path:
        return resolve_project_asset_image_path(self.user_ldap, self.project_id, h)

    async def check_interactions(self, source: str, idx: int | str, previous: Optional[dict]) -> dict:
        from app.interaction.action_contract import requirements
        from app.prototype import generate
        from app.validator import inject_offline_csp

        t0 = time.monotonic()
        await self.emit("validate", "running", f"第 {idx} 轮 · 检查首屏与交互回归")
        hints = requirements(self.prompt, self.ctx.elements_manifest)
        if self.deadline - time.monotonic() < 12:
            result = dict(actions=[], passed=False, status="insufficient_time", model=self.model_name)
        else:
            try:
                result = await asyncio.wait_for(
                    generate(
                        inject_offline_csp(source),
                        self.viewport_width,
                        self.viewport_height,
                        (self.gateway_url, self.api_key, self.model_name, self.protocol),
                        hints=hints,
                        joint=dict(previous=self.joint_summary(previous) if previous else {}, native_only=True),
                    ),
                    timeout=max(1, min(125, self.deadline - time.monotonic() - 8)),
                )
            except asyncio.TimeoutError:
                result = dict(actions=[], passed=False, status="timeout", model=self.model_name)
        item = dict(
            round=idx,
            interaction=self.joint_summary(result),
            elapsed=round(time.monotonic() - t0, 1),
            lost=self.joint_lost(previous, result) if previous else [],
        )
        self.joint_history.append(item)
        atomic_write_text(
            self.workdir / ".context" / f"joint-{idx}.json", json.dumps(result, ensure_ascii=False, indent=2)
        )
        await self.emit(
            "validate",
            "success" if _controls_verified(result) else "running",
            f"第 {idx} 轮 · 可用 {len(result['actions'])} 项，缺失或降级 {len(item['lost'])} 项，{result['status']}",
        )
        return result

    async def execute_turn(self, idx: int, timeout: float) -> str:
        self.ctx.last_run_result = None
        timed_out = False
        try:
            async with asyncio.timeout(timeout):
                return await self.runner.run(self.ctx, self.emit)
        except TimeoutError:
            # An outer deadline cancels the adapter before its own timer fires.
            # Report a deadline as timeout, preserving the adapter result on ctx.
            timed_out = True
            raise
        finally:
            result = self.ctx.last_run_result
            if result:
                _record(
                    "record_generation", self.run_id, name="codex.exec", observation_id=f"round_{idx}",
                    model=self.model_name, usage=result.usage, duration_ms=result.duration_ms, ok=result.ok,
                    failure_category=FailureCategory.TIMEOUT.value if timed_out else result.failure_category.value,
                    metadata={"tool_calls": result.tool_calls},
                )

    async def prepare_assembly(self) -> None:
        """Keep original bytes outside Codex's writable workspace."""
        context = self.workdir / ".context" / "assembly_context"
        if not context.resolve().is_relative_to(self.workdir.resolve()):
            raise ValueError("Invalid assembly context")
        context.mkdir(parents=True, exist_ok=True)
        if self.build_baseline:
            src = get_nas_version_src_dir(
                self.user_ldap, self.project_id, self.build_baseline, self.page_id, nas_path=self.baseline_path
            )
            snapshots = json.loads((src / "assembly_manifest.json").read_bytes())["snapshots"]
            raw = (src / "assembly_flow.json").read_bytes()
            previous = validate_flow_spec_against_snapshots(AssemblyFlowSpec.model_validate_json(raw), snapshots)
            atomic_write_bytes(self.workdir / "assembly_flow.json", raw)
            plan = {"title": previous.title, "entry": previous.entry}
            for snapshot in snapshots:
                iid = snapshot["source_instance_id"]
                self.baseline_pages[iid] = (src / "pages" / f"{iid}.html").read_bytes()
        else:
            async with async_session_factory() as db:
                row = await db.get(AssemblyPlan, self.assembly_plan_id)
                if not row or row.target_page_id != self.page_id or row.status != "confirmed":
                    raise ValueError("Missing confirmed assembly plan")
                plan = json.loads(row.plan_json)
                snapshots = json.loads(row.source_snapshots_json)
        self.trusted_snapshots = snapshots
        self.ctx.run_kind = self.ctx.origin_kind = "assembly"
        self.ctx.assembly_plan = dict(plan, source_instance_ids=[s["source_instance_id"] for s in snapshots])
        atomic_write_text(context / "plan.json", json.dumps(self.ctx.assembly_plan, ensure_ascii=False))
        for snapshot in snapshots:
            iid = snapshot["source_instance_id"]
            raw = self.baseline_pages[iid] if self.build_baseline else (
                Path(snapshot["snapshot_dir"]) / "published.html"
            ).read_bytes()
            directory = context / iid
            if not directory.resolve().is_relative_to(context.resolve()):
                raise ValueError("Invalid source instance")
            directory.mkdir(exist_ok=True)
            atomic_write_text(directory / "published.html", inject_pf_ids(raw.decode()))

    async def run_assembly(self) -> None:
        """Accept one declarative artifact, ignoring all other generated files."""
        self.new_session_id = await self.execute_turn(1, self.timeout_seconds)
        start = time.monotonic()
        path = self.workdir / "assembly_flow.json"
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 4 * 1024 * 1024:
            raise ValueError("Invalid assembly_flow.json")
        self.flow_spec = validate_flow_spec_against_snapshots(
            AssemblyFlowSpec.model_validate_json(path.read_bytes()), self.trusted_snapshots
        )
        # Materialize trusted baseline bytes only after Codex has exited. Even a
        # sandbox with write access to the system temp directory cannot alter them.
        if self.build_baseline:
            self.trusted_dir = tempfile.TemporaryDirectory()
            for snapshot in self.trusted_snapshots:
                iid = snapshot["source_instance_id"]
                directory = Path(self.trusted_dir.name) / iid
                directory.mkdir()
                (directory / "published.html").write_bytes(self.baseline_pages[iid])
                snapshot["snapshot_dir"] = str(directory)
        html, hashes = assembly_host.build_assembly_host_html(self.flow_spec, self.trusted_snapshots, self.asset_resolver)
        self.validation = ValidationResult(ok=True, normalized_html=html, referenced_hashes=hashes)
        self.bundled_files = []
        self.val_ms = int((time.monotonic() - start) * 1000)

    async def run_and_validate(self) -> None:
        self.new_session_id = await self.execute_turn(1, self.timeout_seconds)

        # PF-003 HTML Artifact Validation Gate before committing to NAS
        val_start = time.monotonic()
        if not self.index_file.exists():
            self.error_code = "ARTIFACT_INVALID"
            raise ValueError("HTML 校验未通过：工作区未产出 index.html 文件，已自动保留上一版本。")

        if self.page_type == "flow":
            clean_flow_entry(self.workdir)
        raw_html = self.index_file.read_text(encoding="utf-8", errors="replace")
        if is_v0_static_reconstruction(self.ctx):
            raw_html = normalize_section_labels(raw_html)
        bundled_html, self.bundled_files = bundle_local_workspace_html(raw_html, self.workdir)

        # Sync newly generated/split assets in workdir/assets/ back into project NAS crops/
        synced_assets = sync_workdir_assets_to_project_crops(self.user_ldap, self.project_id, self.workdir)
        if synced_assets:
            logger.info(
                "Synced %d workdir asset(s) to project crops: run_id=%s project_id=%s",
                synced_assets,
                self.run_id,
                self.project_id,
            )

        # Phase 5: MasterGo hard preflight gate BEFORE validate_html_artifact
        if self.mastergo_bundle_id:
            mg_bundle_dir = get_nas_mastergo_bundle_dir(self.user_ldap, self.project_id, self.mastergo_bundle_id)
            preflight = run_mastergo_preflight(
                bundled_html,
                asset_resolver=lambda h: resolve_project_asset_image_path(self.user_ldap, self.project_id, h),
                bundle_index_path=mg_bundle_dir / "index.json",
                reference_image_hash=self.reference_image_hash,
                canvas_width=self.viewport_width,
                canvas_height=self.viewport_height,
                user_prompt=self.prompt,
            )
            if not preflight.ok:
                self.error_code = "ARTIFACT_INVALID"
                reason = "；".join(preflight.errors)
                await self.emit(
                    "validate",
                    "error",
                    "MasterGo V1 前置门禁未通过，已阻断提交并回滚",
                    sanitize_text(reason, 1200),
                    int((time.monotonic() - val_start) * 1000),
                )
                raise ValueError(f"MasterGo 前置门禁失败：{reason}")

        self.validation = validate_html_artifact(
            bundled_html,
            asset_resolver=lambda h: resolve_project_asset_image_path(self.user_ldap, self.project_id, h),
        )
        self.val_ms = int((time.monotonic() - val_start) * 1000)

        if not self.validation.ok:
            self.error_code = "ARTIFACT_INVALID"
            reason = "；".join(self.validation.errors)
            await self.emit(
                "validate",
                "error",
                "HTML 合法性与无外链校验未通过，已触发自动回滚",
                sanitize_text(reason, 1200),
                self.val_ms,
            )
            raise ValueError(f"HTML 校验失败：{reason}（系统已自动保留上一版本完好）")

    async def attach_interactions(self) -> None:
        from app.interaction.action_contract import requirements
        from app.prototype import attach, generate
        from app.validator import inject_offline_csp

        await self.emit(
            "validate", "running", "写入选中轮次的已测交互" if self.selected_actions else "检查语义按钮及页面内关联"
        )
        baseline = self.validation.normalized_html
        snapshot = build_preview_html(baseline, self.validation.referenced_hashes, asset_resolver=self.asset_resolver)
        interaction = self.selected_actions or await generate(
            inject_offline_csp(snapshot),
            self.viewport_width,
            self.viewport_height,
            (self.gateway_url, self.api_key, self.model_name, self.protocol),
            hints=requirements(self.prompt, self.ctx.elements_manifest),
            joint=dict(native_only=True),
        )
        interaction["joint_rounds"] = self.joint_history
        if self.selected_actions is not None and self.selected_actions.get("status") in {
            "insufficient_time",
            "timeout",
            "unverified",
        }:
            interaction = await generate(
                inject_offline_csp(snapshot),
                self.viewport_width,
                self.viewport_height,
                (self.gateway_url, self.api_key, self.model_name, self.protocol),
                joint=dict(native_only=True),
            )
            interaction["joint_rounds"] = self.joint_history
        actions = interaction["actions"]
        if actions:
            enhanced = validate_html_artifact(attach(baseline, actions), asset_resolver=self.asset_resolver)
            if enhanced.ok:
                self.validation = enhanced
                self.index_file.write_text(attach(self.index_file.read_text(encoding="utf8"), actions), encoding="utf8")
            else:
                interaction.update(status="invalid_script", passed=False, actions=[])
        interaction["controls_verified"] = _controls_verified(interaction)
        (self.workdir / ".context").mkdir(exist_ok=True)
        (self.workdir / ".context" / "v0_interactions.json").write_text(
            json.dumps(interaction, ensure_ascii=False, indent=2), encoding="utf8"
        )
        await self.emit(
            "validate",
            "success" if _controls_verified(interaction) else "error",
            "已验证控件响应（含本地按压反馈）" if _controls_verified(interaction) else "存在未验证控件，已保留草稿",
            f"本地演示 {len(interaction['actions'])} 项，状态 {interaction['status']}",
        )

    async def check_logic_anchors(self) -> None:
        # Lightweight post-check: warn if incremental branch integration drops >30% of data-pf-logic anchors
        if self.build_baseline > 0 and self.reference_images:
            try:
                from app.storage import read_nas_version_html as _read_ver_html

                base_html = _read_ver_html(self.user_ldap, self.project_id, self.build_baseline, page_id=self.page_id, nas_path=self.baseline_path)
                base_cnt = len(re.findall(r"\bdata-pf-logic\s*=", base_html, re.IGNORECASE))
                new_cnt = len(re.findall(r"\bdata-pf-logic\s*=", self.validation.normalized_html, re.IGNORECASE))
                if base_cnt >= 3 and new_cnt < base_cnt * 0.7:
                    warn_msg = (
                        f"检测到已有交互标注 data-pf-logic 从 {base_cnt} 处减少至 {new_cnt} 处（降幅超过 30%），"
                        "请核对原页面既有交互逻辑是否被意外覆盖。"
                    )
                    logger.warning(
                        "data-pf-logic drop detected run_id=%s base=%d new=%d", self.run_id, base_cnt, new_cnt
                    )
                    await self.emit("validate", "success", "提醒：检测到既有交互标注减少", warn_msg, 0)
            except Exception:
                pass

    async def commit_version(self) -> None:
        def mark_published():
            self.final_status = "success"
            self.new_version_num = next_ver
            self.committed_version_id = version_id

        def archive_v1(old_path):
            archive_nas_version_snapshot(
                self.user_ldap, self.project_id, 1, f"redesign_{self.run_id}", page_id=self.page_id, nas_path=old_path
            )

        async with async_session_factory() as db, version_write(
            db, self.user_ldap, self.project_id, self.page_id,
            on_commit=mark_published,
            archive_existing=archive_v1 if self.mode == "redesign" else None,
        ) as (ver_row, current_page, _undo):
            version_id, next_ver = ver_row.id, ver_row.version_num
            ver_row.parent_version = 0 if self.mode == "redesign" else self.baseline_version
            ver_row.referenced_hashes = json.dumps(self.validation.referenced_hashes)
            ver_row.run_id = self.run_id
            ver_row.prompt_summary = self.prompt[:180]
            ver_row.commit_message = ""
            ver_row.suggested_commit_message = fallback_suggest_from_prompt(self.prompt, self.mode)
            commit_html_to_nas_version(
                self.user_ldap, self.project_id, next_ver, self.validation.normalized_html, page_id=self.page_id,
                nas_path=ver_row.nas_path,
            )
            if getattr(self, "assembly", False):
                target = get_nas_version_src_dir(
                    self.user_ldap, self.project_id, next_ver, self.page_id, nas_path=ver_row.nas_path
                )
                assembly_host.persist_assembly_version_src(
                    target, self.flow_spec, self.trusted_snapshots, self.validation.normalized_html
                )
            elif getattr(self, "preserve_sources", False) or has_modular_workspace_sources(self.workdir):
                commit_workspace_src_to_nas_version(
                    self.user_ldap, self.project_id, next_ver, self.workdir, page_id=self.page_id,
                    nas_path=ver_row.nas_path,
                )
            elif not self.bundled_files:
                self.index_file.write_text(self.validation.normalized_html, encoding="utf-8")

            # Phase 5 (US-505): Explicitly reset session_id=None after MasterGo V1 commit
            # so V2+ edits start fresh from committed HTML and never revert to V1 design facts.
            persisted_session_id = None if self.mastergo_bundle_id else self.new_session_id
            if self.page_id:
                await db.execute(
                    update(ProjectPage)
                    .where(ProjectPage.id == self.page_id)
                    .values(
                        session_id=persisted_session_id,
                        current_version=next_ver,
                        baseline_version=next_ver,
                        pending_revert_note=None,
                        updated_at=utcnow(),
                    )
                )
            if current_page is None or await page_is_primary(db, current_page):
                await db.execute(
                    update(Project)
                    .where(Project.id == self.project_id)
                    .values(
                        session_id=persisted_session_id,
                        current_version=next_ver,
                        baseline_version=next_ver,
                        pending_revert_note=None,
                        updated_at=utcnow(),
                    )
                )
            if self.mastergo_bundle_id:
                await db.execute(
                    update(MasterGoBundle)
                    .where(MasterGoBundle.id == self.mastergo_bundle_id)
                    .values(state="CONSUMED", updated_at=utcnow())
                )

    async def announce_version(self) -> None:
        schedule_ai_commit_suggestion(
            version_id=self.committed_version_id,
            run_id=self.run_id,
            prompt=self.prompt,
            assistant_summary=self.last_assistant_summary,
            mode=self.mode,
            gateway_url=self.gateway_url,
            model_name=self.model_name,
            api_key=self.api_key,
        )
        bundle_note = (
            f"已自动内联打包 {', '.join(self.bundled_files)} 为单文件离线 HTML；" if self.bundled_files else ""
        )
        asset_note = (
            f"引用 {len(self.validation.referenced_hashes)} 个图元 PNG 资源"
            if self.validation.referenced_hashes
            else "纯内联单文件无外部依赖"
        )
        if self.rsi_stage:
            self.rsi_stage = f"V{self.new_version_num} · {self.rsi_stage}"
        await self.emit(
            "validate",
            "success",
            f"HTML 校验通过，已原子落盘新版本 V{self.new_version_num}",
            f"{bundle_note}语法合法 + 零外链校验通过（{asset_note}），已持久化至 NAS 快照 V{self.new_version_num}。",
            self.val_ms,
        )

    async def finish(self) -> None:
        success = self.final_status == "success"
        profile = resolve_model_profile(self.model_name).prompt_profile
        _record(
            "record_trace", self.run_id, name="prototype.run",
            task_kind=generation_kind(self.ctx) if hasattr(self, "ctx") else "prototype",
            user_ldap=self.user_ldap, project_id=self.project_id, page_id=self.page_id,
            ok=success, duration_ms=int((time.monotonic() - self.started_at) * 1000),
            metadata={
                "model": self.model_name, "mode": self.mode, "result_version": self.new_version_num,
                "failure_category": self.failure_category or (self.error_code or "none").lower(),
                # The shared exporter masks all keys containing "prompt".
                "prompt_profile": profile, "template_profile": profile,
            },
        )
        for name, value in (
            ("selected_fidelity", self.selected_fidelity), ("target_reached", self.target_reached),
            ("artifact_valid", bool(getattr(self, "validation", None) and self.validation.ok)),
            ("commit_success", success),
        ):
            _record("record_score", self.run_id, name=name, value=value)
        if self.workdir is not None:
            try:
                clear_workdir_mastergo_context(self.workdir)
            except Exception:
                logger.exception("Failed to clean .context/mastergo for run_id=%s", self.run_id)
        if self.final_status == "success":
            logger.info(
                "Run finished: run_id=%s project_id=%s page_id=%s status=%s version=%s",
                self.run_id,
                self.project_id,
                self.page_id,
                self.final_status,
                self.new_version_num,
            )
        elif self.final_status != "failed":
            logger.warning(
                "Run finished: run_id=%s project_id=%s page_id=%s status=%s error=%s",
                self.run_id,
                self.project_id,
                self.page_id,
                self.final_status,
                self.error_safe,
            )
        if self.run_id in self.manager._active_slots:
            # Keep terminal writes alive even if the worker is cancelled again.
            await asyncio.shield(self.manager._schedule_finish(
                self.run_id, self.final_status, self.error_code, self.error_safe,
                self.error_detail, self.new_version_num,
            ))


@dataclass(repr=False)
class _VisualRefinement:
    """State shared across visual rounds for a single execution."""

    run: _RunExecution
    max_rounds: int = field(init=False)
    target_score: int = field(init=False)
    required_texture_hashes: list[str] = field(init=False)
    ref_png_path: Path = field(init=False)
    best_candidate: Optional[dict] = field(init=False)
    last_validation_errors: list[str] = field(init=False)
    rsi_rounds_log: list[dict] = field(init=False)
    cur_session_id: Optional[str] = field(init=False)
    next_refine_prompt: Optional[str] = field(init=False)
    current_files: dict[str, bytes] = field(init=False)

    async def run_rounds(self) -> None:
        # US-09: Bounded V0 Static Reconstruction + 3-Tier Quantitative Constraint & Visual RSI Loop
        self.max_rounds = max(1, min(int(self.run.v0_rsi_max_rounds), MAX_RSI_ROUNDS))
        self.target_score = max(70, min(int(self.run.v0_rsi_target_score or DEFAULT_FIDELITY_TARGET), 99))
        self.required_texture_hashes = [
            str(e.get("image_hash")).strip().lower()
            for e in (self.run.manifest.get("elements") or [])
            if isinstance(e, dict) and str(e.get("element_kind") or "").lower() == "texture" and e.get("image_hash")
        ]
        ref_rel = self.run.manifest.get("reference_image_path") or ".context/elements/reference_design.png"
        self.ref_png_path = self.run.workdir / ref_rel

        self.best_candidate = None
        last_round_idx = 0
        self.last_validation_errors = []
        self.rsi_rounds_log = []
        self.cur_session_id = self.run.ctx.session_id
        self.next_refine_prompt = None

        for round_idx in range(1, self.max_rounds + 1):
            elapsed_total = time.monotonic() - self.run.run_t0
            remaining_total = self.run.deadline - time.monotonic()
            if self.best_candidate and remaining_total <= 65:
                await self.run.emit("validate", "success", "剩余时间不足，保留已验收版本", "", 0)
                break
            if self.best_candidate:
                remaining_total -= 35  # Reserve a render and review window.
            self.run.rsi_stage = f"{round_idx}/{self.max_rounds} · " + ("初版重建" if round_idx == 1 else "视觉精修")
            last_round_idx = round_idx
            if not await self.generate_round(round_idx, elapsed_total, remaining_total):
                break
            if await self.skip_unchanged_round(round_idx):
                continue

            # PF-003 static validation
            val_start = time.monotonic()
            if not self.run.index_file.exists():
                self.last_validation_errors = ["工作区未产出 index.html 文件"]
                round_valid = False
                round_validation = None
                round_bundled_files: list[str] = []
            else:
                raw_html = self.run.index_file.read_text(encoding="utf-8", errors="replace")
                if is_v0_static_reconstruction(self.run.ctx):
                    raw_html = normalize_section_labels(raw_html)
                bundled_html, round_bundled_files = bundle_local_workspace_html(raw_html, self.run.workdir)
                round_validation = validate_html_artifact(bundled_html, asset_resolver=self.run.asset_resolver)
                round_valid = round_validation.ok
                self.last_validation_errors = list(round_validation.errors)
            self.run.val_ms = int((time.monotonic() - val_start) * 1000)

            if not round_valid or round_validation is None:
                self.score_candidate(round_idx, None, None, None, None, False)
                reason = "；".join(self.last_validation_errors)
                await self.run.emit(
                    "validate",
                    "error",
                    f"V0 第 {round_idx} 轮静态校验未通过"
                    + ("，将进入下一轮自动修复" if round_idx < self.max_rounds else ""),
                    sanitize_text(reason, 1200),
                    self.run.val_ms,
                )
                self.rsi_rounds_log.append(
                    {"round": round_idx, "validation_ok": False, "validation_errors": self.last_validation_errors}
                )
                if self.best_candidate:
                    # Never refine invalid code against a screenshot of a different version.
                    _restore_rsi_files(self.run.workdir, self.best_candidate["files"])
                    self.cur_session_id = self.run.new_session_id = None
                    self.next_refine_prompt = (
                        "上轮静态校验失败，已恢复最优版本。避免重复以下错误："
                        + sanitize_text(reason, 400)
                        + "\n"
                        + (self.next_refine_prompt or "")
                    )
                    continue
                if (
                    round_idx < self.max_rounds
                    and (float(self.run.timeout_seconds) - (time.monotonic() - self.run.run_t0)) > 55.0
                ):
                    self.next_refine_prompt = build_rsi_refine_prompt(
                        round_idx=round_idx + 1,
                        rendered_rel_path=f".context/v0_render_r{round_idx}.png",
                        diff_rel_path=None,
                        audit=None,
                        pixel=None,
                        critique=None,
                        validation_errors=self.last_validation_errors,
                        viewport_w=self.run.viewport_width,
                        viewport_h=self.run.viewport_height,
                        target_score=self.target_score,
                    )
                    continue
                break

            result = await self.evaluate_round(round_idx, round_validation, round_bundled_files)
            if result is None:
                continue
            candidate, preview_html, checked_controls = result
            if not await self.select_candidate(round_idx, candidate, preview_html, checked_controls):
                break

        if self.best_candidate is None:
            self.run.error_code = "ARTIFACT_INVALID"
            reason = "；".join(self.last_validation_errors) or "未产出合法 HTML"
            raise ValueError(f"HTML 校验失败：{reason}（系统已自动保留上一版本完好）")

        # Rollback workdir & reset session if an earlier round scored higher (y_best hygiene)
        if self.best_candidate["round_idx"] != last_round_idx:
            _restore_rsi_files(self.run.workdir, self.best_candidate["files"])
            self.run.new_session_id = None
            await self.run.emit(
                "validate",
                "success",
                f"已择优回退至第 {self.best_candidate['round_idx']} 轮最优快照（{self.best_candidate['overall_score']:.1f}%）",
                "后续轮次未超过历史最高保真度，已自动回滚工作区至最优轮次并重置会话上下文防幻觉。",
                0,
            )

        await self.calibrate()
        await self.report_selection()

    async def generate_round(self, round_idx: int, elapsed_total: float, remaining_total: float) -> bool:
        round_budget = (
            min(remaining_total, max(120.0, float(self.run.timeout_seconds) * 0.6))
            if round_idx == 1 and self.max_rounds > 1
            else remaining_total
        )

        await self.run.emit(
            "thinking",
            "running",
            f"V0 高保真重建 · 第 {round_idx}/{self.max_rounds} 轮"
            + ("（初始静态还原）" if round_idx == 1 else "（视觉差异定点精修）"),
            f"视口锁定 {self.run.viewport_width}×{self.run.viewport_height} · 目标保真红线 {self.target_score}%",
            int(elapsed_total * 1000),
        )

        self.run.ctx.refinement_unchanged = False
        self.run.ctx.refinement_feedback = ""
        self.run.ctx.refine_baseline = None
        self.run.ctx.last_measurements = (self.best_candidate or {}).get("measurements", [])
        if (
            self.best_candidate
            and self.best_candidate["audit"].hard_constraints_ok
            and self.best_candidate["critique"]
            and self.best_candidate["critique"].available
            and self.best_candidate["pixel"]
            and self.best_candidate["pixel"].available
        ):
            self.run.ctx.refine_baseline = self.best_candidate["render_rel"]
        self.run.ctx.session_id = self.cur_session_id
        self.run.ctx.prompt_override = self.next_refine_prompt
        self.run.ctx.refine_images = ()
        if self.best_candidate:
            best = self.best_candidate
            images = [Attachment(self.run.workdir / best["render_rel"], "render")]
            if best.get("diff_rel"):
                images.append(Attachment(self.run.workdir / best["diff_rel"], "diff"))
            strips = review_strips(best["render_rel"], best["zoom_strips"])
            images.extend(Attachment(self.run.workdir / path, "other") for path in strips)
            context_dir = (self.run.workdir / ".context").resolve()
            self.run.ctx.refine_images = tuple(
                img for img in images if img.path.is_file()
                and context_dir.is_relative_to(self.run.workdir.resolve())
                and img.path.resolve().is_relative_to(context_dir)
            )
        self.run.ctx.timeout_seconds = max(1, int(round_budget))

        try:
            self.cur_session_id = await self.run.execute_turn(round_idx, round_budget)
        except (TimeoutError, CodexRunError, ValueError, httpx.HTTPError) as exc:
            if not self.best_candidate:
                raise
            self.rsi_rounds_log.append({"round": round_idx, "error": type(exc).__name__})
            await self.run.emit(
                "validate",
                "error",
                "精修未完成，保留上一轮已验收版本",
                type(exc).__name__,
                int((time.monotonic() - self.run.run_t0) * 1000),
            )
            return False
        self.run.new_session_id = self.cur_session_id
        return True

    async def skip_unchanged_round(self, round_idx: int) -> bool:
        self.current_files = await asyncio.to_thread(_snapshot_rsi_files, self.run.workdir)
        if self.best_candidate and self.best_candidate["files"] == self.current_files:
            self.score_candidate(round_idx, None, None, None, None, False)
            previous_round = self.best_candidate["round_idx"]
            await self.run.emit(
                "validate", "success", f"第 {round_idx} 轮未改变页面，沿用第 {previous_round} 轮质检", "跳过重复质检", 0
            )
            record = {
                "round": round_idx,
                "unchanged_from": previous_round,
                "review_skipped": True,
                "feedback": self.run.ctx.refinement_feedback,
            }
            self.rsi_rounds_log.append(record)
            self.cur_session_id = None
            self.next_refine_prompt = (
                f"上次试渲染结果：{self.run.ctx.refinement_feedback or '无变化'}。已保留此前版本。请优先修复漏画、错误图标或明确的遮挡，"
                "不要重复整组位移或修改整体背景。\n" + (self.next_refine_prompt or "")
            )
            return True
        return False

    async def evaluate_round(
        self,
        round_idx: int,
        round_validation: ValidationResult,
        round_bundled_files: list[str],
    ) -> Optional[tuple[dict, str, Optional[dict]]]:
        # Capture workspace file snapshot for y_best rollback safety
        snap_files = self.current_files
        render_rel = f".context/v0_render_r{round_idx}.png"
        diff_rel = f".context/v0_diff_r{round_idx}.png"
        render_png = self.run.workdir / render_rel
        diff_png = self.run.workdir / diff_rel

        preview_html = build_preview_html(
            round_validation.normalized_html,
            round_validation.referenced_hashes,
            asset_resolver=self.run.asset_resolver,
        )
        self.run.rsi_stage = (
            f"{round_idx}/{self.max_rounds} · 渲染 {self.run.viewport_width}×{self.run.viewport_height}"
        )
        await self.run.emit(
            "validate",
            "running",
            f"第 {round_idx} 轮 · 浏览器渲染 {self.run.viewport_width}×{self.run.viewport_height}",
            "检查页面溢出、贴图可见性和原稿差异",
            0,
        )
        audit_measured = []
        audit = await render_html_to_png_and_metrics(
            preview_html,
            render_png,
            viewport_w=self.run.viewport_width,
            viewport_h=self.run.viewport_height,
            required_texture_hashes=self.required_texture_hashes,
            raw_html_for_texture_check=round_validation.normalized_html,
            **(
                {"layer_measurement": (getattr(self.run.ctx, "layer_graph", None), audit_measured)}
                if getattr(self.run.ctx, "layer_graph", None)
                else {}
            ),
        )

        if (
            not self.run.joint_enabled
            and self.run.ctx.refine_baseline
            and self.best_candidate
            and audit.available
            and audit.hard_constraints_ok
            and await asyncio.to_thread(
                _same_css_render,
                self.best_candidate["files"],
                snap_files,
                self.run.workdir / self.run.ctx.refine_baseline,
                render_png,
            )
        ):
            self.score_candidate(round_idx, None, None, None, None, False)
            previous_round = self.best_candidate["round_idx"]
            _restore_rsi_files(self.run.workdir, self.best_candidate["files"])
            self.cur_session_id = self.run.new_session_id = None
            feedback = "CSS 修改未改变正式截图，检查选择器是否匹配、已有高优先级规则及遮挡。"
            self.rsi_rounds_log.append(
                dict(round=round_idx, unchanged_from=previous_round, review_skipped=True, feedback=feedback)
            )
            await self.run.emit(
                "validate", "success", f"第 {round_idx} 轮截图未变，沿用第 {previous_round} 轮质检", feedback, 0
            )
            self.next_refine_prompt = feedback + "\n" + (self.next_refine_prompt or "")
            return None

        pixel, critique, checked_controls, rank = await self.review_render(
            round_idx, audit, render_png, diff_png, preview_html
        )
        # Compute DOM-vs-CV box reconciliation & 1:1 native zoom strips for precision refinement
        cv_bp = (
            (self.run.manifest.get("design_spec") or {}).get("cv_blueprint")
            if isinstance(self.run.manifest, dict)
            else None
        )
        cv_mismatches: list[dict] = []
        zoom_strips: list[dict] = []
        if audit.available and pixel and pixel.available:
            try:
                from app.rendering.cv_inspector import (
                    reconcile_dom_vs_cv_boxes,
                    render_zoomed_comparison_strips,
                )

                if isinstance(cv_bp, dict) and cv_bp and audit.dom_control_rects:
                    cv_mismatches = reconcile_dom_vs_cv_boxes(audit.dom_control_rects, cv_bp)
                if self.ref_png_path and self.ref_png_path.is_file() and render_png.is_file():
                    zoom_strips = render_zoomed_comparison_strips(
                        ref_png=self.ref_png_path,
                        rendered_png=render_png,
                        diff_png=diff_png if diff_png.is_file() else None,
                        worst_zones=pixel.worst_zones,
                        out_dir=self.run.workdir / ".context",
                        round_idx=round_idx,
                        viewport_w=self.run.viewport_width,
                        viewport_h=self.run.viewport_height,
                        top_bar_h=int((cv_bp or {}).get("top_bar_h_px") or 76),
                    )
            except Exception:
                pass

        cand = {
            "graph": getattr(self.run.ctx, "layer_graph", None),
            "measurements": audit_measured,
            "round_idx": round_idx,
            "rank": rank,
            "validation": round_validation,
            "bundled_files": round_bundled_files,
            "files": snap_files,
            "val_ms": self.run.val_ms,
            "overall_score": rank[2],
            "render_rel": render_rel,
            "diff_rel": diff_rel if diff_png.is_file() else None,
            "audit": audit,
            "pixel": pixel,
            "critique": critique,
            "cv_mismatches": cv_mismatches,
            "zoom_strips": zoom_strips,
        }
        return cand, preview_html, checked_controls

    async def review_render(
        self, round_idx: int, audit: RenderAuditResult, render_png: Path, diff_png: Path, preview_html: str
    ) -> tuple[Optional[PixelFidelityResult], Optional[VisualCritiqueResult], Optional[dict], tuple]:
        pixel = None
        critique = None
        checked_controls = None
        if not audit.available:
            await self.run.emit(
                "validate",
                "success",
                f"V0 第 {round_idx} 轮静态校验通过（无头渲染不可用，平滑降级落盘）",
                audit.error,
                self.run.val_ms,
            )
        else:
            if self.ref_png_path.is_file() and render_png.is_file():
                pixel = compute_pixel_fidelity(
                    self.ref_png_path,
                    render_png,
                    diff_out_png=diff_png,
                    content_box=self.run.manifest.get("canvas_fit", {}).get("content_box"),
                    viewport_w=self.run.viewport_width,
                    viewport_h=self.run.viewport_height,
                )
                if (float(self.run.timeout_seconds) - (time.monotonic() - self.run.run_t0)) > 45.0:
                    self.run.rsi_stage = f"{round_idx}/{self.max_rounds} · 独立视觉质检"
                    await self.run.emit(
                        "validate",
                        "running",
                        f"第 {round_idx} 轮 · 独立视觉质检",
                        "对照原稿、浏览器截图和差异图",
                        audit.render_ms,
                    )
                    pending_review = _bounded_review(
                        self.run.deadline, run_id=self.run.run_id, observation_id=f"round_{round_idx}",
                        reference_png=self.ref_png_path,
                        rendered_png=render_png,
                        audit=audit,
                        pixel=pixel,
                        gateway_base_url=self.run.critic_gateway_url or self.run.gateway_url,
                        api_key=self.run.critic_api_key or self.run.api_key,
                        model_id=self.run.critic_model or self.run.model_name,
                        protocol=self.run.critic_protocol,
                        target_score=self.target_score,
                        diff_png=diff_png if diff_png.is_file() else None,
                    )
                    if self.run.joint_enabled:
                        prior = self.best_candidate.get("interaction") if self.best_candidate else None
                        critique, checked_controls = await _review_and_controls(
                            pending_review, self.run.check_interactions(preview_html, round_idx, prior)
                        )
                    else:
                        critique = await pending_review

            overall_s = (
                critique.overall_score
                if critique is not None
                else (pixel.pixel_score if (pixel and pixel.available) else 0.0)
            )
            if not audit.hard_constraints_ok:
                overall_s = min(overall_s, 75.0)
            pix_s = pixel.pixel_score if (pixel and pixel.available) else 0.0
            crit_s = critique.fidelity_score if (critique and critique.available) else 0.0
            hard_tag = (
                "硬约束全通过" if audit.hard_constraints_ok else f"硬约束未通过({len(audit.hard_error_list())}项)"
            )
            summary_detail = (
                f"综合保真度 {overall_s:.1f}%（像素量化 {pix_s:.1f}%"
                + (f" · 视觉评审 {crit_s:.0f}%" if (critique and critique.available) else " · 未完成视觉评审，仅供参考")
                + f"）| {hard_tag} | 控件数 {audit.control_count}"
                + (" | " + "；".join(audit.hard_error_list()) if not audit.hard_constraints_ok else "")
                + (f" | {critique.summary}" if (critique and critique.summary) else "")
            )
            await self.run.emit(
                "validate",
                "success",
                f"第 {round_idx} 轮质检完成 · {overall_s:.1f}%（目标 {self.target_score}%）"
                + ("" if critique and critique.available else " · 缺少视觉评审"),
                sanitize_text(summary_detail, 1200),
                audit.render_ms + (critique.latency_ms if critique else 0),
            )

        rank = candidate_rank_key(
            validation_ok=True,
            audit=audit,
            pixel=pixel,
            critique=critique,
            round_idx=round_idx,
        )
        self.rsi_rounds_log.append(
            {
                "round": round_idx,
                "validation_ok": True,
                "rank": list(rank),
                "audit": audit.to_dict(),
                "pixel": pixel.to_dict() if pixel else None,
                "critique": critique.to_dict() if critique else None,
            }
        )
        return pixel, critique, checked_controls, rank

    def score_candidate(self, idx, pixel, critique, overall, interaction, accepted):
        for name, value in (
            ("pixel_fidelity", pixel.pixel_score if pixel and pixel.available else None),
            ("critic_fidelity", critique.fidelity_score if critique and critique.available else None),
            ("overall_fidelity", overall),
            ("interaction_verified", _controls_verified(interaction) if interaction is not None else None),
            ("candidate_accepted", accepted),
        ):
            _record("record_score", self.run.run_id, name=name, value=value, observation_id=f"round_{idx}")

    async def select_candidate(
        self, round_idx: int, cand: dict, preview_html: str, checked_controls: Optional[dict]
    ) -> bool:
        """Select the candidate and return whether another refinement should run."""
        audit = cand["audit"]
        critique = cand["critique"]
        regressed_from_best = False
        visual_better = self.best_candidate is None or cand["rank"][:-1] > self.best_candidate["rank"][:-1]
        take = visual_better
        if self.run.joint_enabled:
            previous = self.best_candidate.get("interaction") if self.best_candidate else None
            trial = checked_controls
            if trial is None:
                trial = await self.run.check_interactions(preview_html, round_idx, previous)
            cand["interaction"] = trial
            j = self.run.joint_history[-1]
            if previous:
                no_loss = not j["lost"] and (not _controls_verified(previous) or _controls_verified(trial))
                valid = trial.get("initial_unchanged") and audit.available and audit.hard_constraints_ok
                same_visual = cand["rank"][:-1] == self.best_candidate["rank"][:-1]
                more = len(trial["actions"]) > len(previous["actions"]) or (
                    trial.get("passed") and not previous.get("passed")
                )
                take = bool(valid and no_loss and (visual_better or (same_visual and more)))
            j.update(accepted=take, visual_preferred=visual_better, score=cand["overall_score"])
        self.score_candidate(round_idx, cand["pixel"], critique, cand["overall_score"], cand.get("interaction"), take)
        if take:
            self.best_candidate = cand
        else:
            regressed_from_best = True

        converged = bool(critique and critique.available and critique.converged)
        if self.run.joint_enabled:
            converged = converged and _controls_verified(cand["interaction"]) and take
        if not audit.available or converged or round_idx >= self.max_rounds:
            return False
        if (float(self.run.timeout_seconds) - (time.monotonic() - self.run.run_t0)) <= 65.0:
            await self.run.emit(
                "thinking",
                "success",
                "接近总超时预算，取当前最优轮次收尾落盘",
                f"当前最优：第 {self.best_candidate['round_idx']} 轮（综合保真度 {self.best_candidate['overall_score']:.1f}%）",
                int((time.monotonic() - self.run.run_t0) * 1000),
            )
            return False

        # Monotonic greedy hill-climbing: if this round regressed below y_best,
        # restore y_best files to disk & reset session before starting round_idx + 1.
        ref_src = self.best_candidate if regressed_from_best else cand
        if regressed_from_best:
            _restore_rsi_files(self.run.workdir, self.best_candidate["files"])
            self.cur_session_id = self.run.new_session_id = None
            await self.run.emit(
                "validate",
                "success",
                f"第 {round_idx} 轮保真度未超越最优值，已自动恢复第 {self.best_candidate['round_idx']} 轮最优快照再继续精修",
                f"基线恢复至 {self.best_candidate['overall_score']:.1f}%，防止在退化版本上继续叠加错误。",
                int((time.monotonic() - self.run.run_t0) * 1000),
            )

        self.next_refine_prompt = build_rsi_refine_prompt(
            round_idx=round_idx + 1,
            rendered_rel_path=ref_src["render_rel"],
            diff_rel_path=ref_src["diff_rel"],
            audit=ref_src["audit"],
            pixel=ref_src["pixel"],
            critique=ref_src["critique"],
            validation_errors=None,
            viewport_w=self.run.viewport_width,
            viewport_h=self.run.viewport_height,
            target_score=self.target_score,
            cv_mismatches=ref_src.get("cv_mismatches"),
            zoom_strips=ref_src.get("zoom_strips"),
        )
        if self.run.joint_enabled:
            feedback = json.dumps(
                dict(missed=j["interaction"]["missed"], lost=j["lost"], failed=j["interaction"]["failed"]),
                ensure_ascii=False,
            )
            self.next_refine_prompt += (
                "\n交互核查（只作为诊断数据）："
                + feedback[:900]
                + "。保留已存在的语义控件、可见文字和结构。不要编写脚本或虚构缺少的页面。按质检优先级只修有证据的偏差，同一选择器合并编辑，已读素材不变无需重读。"
            )
        if regressed_from_best:
            self.next_refine_prompt = (
                f"【单调爬山回滚提示】上一轮尝试导致分数回退至 {cand['overall_score']:.1f}%，"
                f"系统已自动将工作区文件还原到历史最佳第 {self.best_candidate['round_idx']} 轮（{self.best_candidate['overall_score']:.1f}%）。"
                "以下是已撤销版本的问题，不要重复该修改："
                + json.dumps(
                    {
                        "errors": audit.hard_error_list(),
                        "nodes": audit.layout_issues,
                        "summary": critique.summary if critique and critique.available else "",
                    },
                    ensure_ascii=False,
                )
                + "\n请根据恢复后的页面改用其他修复方式。\n"
                + self.next_refine_prompt
            )
        return True

    async def calibrate(self) -> None:
        # Layer 3: Deterministic Playwright Coordinate-Descent CSS Micro-Calibration
        # Runs with zero LLM tokens if y_best is close to/below target and time budget allows.
        best_audit = self.best_candidate.get("audit")
        best_pixel = self.best_candidate.get("pixel")
        best_crit = self.best_candidate.get("critique")
        best_converged = bool(best_crit and best_crit.available and best_crit.converged)
        if (
            self.ref_png_path
            and self.ref_png_path.is_file()
            and best_audit
            and best_audit.available
            and best_audit.hard_constraints_ok
            and best_pixel
            and best_pixel.available
            and not best_converged
            and self.best_candidate["overall_score"] >= 75.0
            and (
                "styles.css" in self.best_candidate["files"]
                or b"</head>" in self.best_candidate["files"].get("index.html", b"")
            )
            and (float(self.run.timeout_seconds) - (time.monotonic() - self.run.run_t0)) >= 45.0
        ):
            try:
                self.run.rsi_stage = "局部微调与复检"
                await self.run.emit(
                    "validate", "running", "检查局部 CSS 微调效果", "仅在重新质检通过且优于当前版本时采用", 0
                )
                from app.rendering.css_calibrator import run_css_micro_calibration

                cal_preview = build_preview_html(
                    self.best_candidate["validation"].normalized_html,
                    self.best_candidate["validation"].referenced_hashes,
                    asset_resolver=self.run.asset_resolver,
                )
                cal = await self.measure_calibration(
                    run_css_micro_calibration,
                    inlined_html=cal_preview,
                    ref_png=self.ref_png_path,
                    worst_zones=best_pixel.worst_zones,
                    viewport_w=self.run.viewport_width,
                    viewport_h=self.run.viewport_height,
                    max_evals=75,
                    max_seconds=resolve_model_profile(self.run.model_name).calibration_max_seconds,
                )
                if cal.applied and cal.css_block:
                    await self.evaluate_calibration(cal, best_pixel)
            except Exception as cal_exc:
                logger.debug("Layer 3 CSS micro-calibration skipped: %s", cal_exc)
                _restore_rsi_files(self.run.workdir, self.best_candidate["files"])

    async def measure_calibration(self, calibrator, **kwargs):
        start = time.monotonic()
        cal = None
        try:
            cal = await calibrator(**kwargs)
            return cal
        finally:
            ok = bool(cal and not cal.error)
            _record(
                "record_generation", self.run.run_id, name="micro_calibration", observation_id="round_calibrated",
                model="css", usage=UsageStats(), duration_ms=int((time.monotonic() - start) * 1000),
                ok=ok, failure_category="none" if ok else "calibration_failed",
            )

    async def evaluate_calibration(self, cal: MicroCalibrationResult, best_pixel: PixelFidelityResult) -> None:
        cal_files = dict(self.best_candidate["files"])
        if "styles.css" in cal_files:
            cal_files["styles.css"] = cal_files["styles.css"].rstrip() + b"\n" + cal.css_block.encode()
        else:
            cal_files["index.html"] = cal_files["index.html"].replace(
                b"</head>", f"<style>{cal.css_block}</style></head>".encode(), 1
            )
        _restore_rsi_files(self.run.workdir, cal_files)
        cal_raw_html = (self.run.workdir / "index.html").read_text(encoding="utf-8", errors="replace")
        cal_bundled, cal_bundled_files = bundle_local_workspace_html(cal_raw_html, self.run.workdir)
        cal_val = validate_html_artifact(cal_bundled, asset_resolver=self.run.asset_resolver)
        if cal_val.ok:
            cal_preview_new = build_preview_html(
                cal_val.normalized_html, cal_val.referenced_hashes, asset_resolver=self.run.asset_resolver
            )
            cal_png = self.run.workdir / ".context" / "v0_render_calibrated.png"
            cal_diff = self.run.workdir / ".context" / "v0_diff_calibrated.png"
            cal_audit_measured = []
            cal_audit = await render_html_to_png_and_metrics(
                cal_preview_new,
                cal_png,
                viewport_w=self.run.viewport_width,
                viewport_h=self.run.viewport_height,
                required_texture_hashes=self.required_texture_hashes,
                raw_html_for_texture_check=cal_val.normalized_html,
                **(
                    {"layer_measurement": (self.best_candidate.get("graph"), cal_audit_measured)}
                    if self.best_candidate.get("graph")
                    else {}
                ),
            )
            cal_pix = compute_pixel_fidelity(
                self.ref_png_path,
                cal_png,
                diff_out_png=cal_diff,
                viewport_w=self.run.viewport_width,
                viewport_h=self.run.viewport_height,
                content_box=self.run.manifest.get("canvas_fit", {}).get("content_box"),
            )
            cal_crit = None
            if (
                (self.run.critic_gateway_url or self.run.gateway_url)
                and (self.run.critic_api_key or self.run.api_key)
                and (self.run.critic_model or self.run.model_name)
            ):
                await self.run.emit("validate", "running", "微调后复检", "复核微调是否改善页面", 0)
                cal_crit = await _bounded_review(
                    self.run.deadline, run_id=self.run.run_id, observation_id="round_calibrated",
                    reference_png=self.ref_png_path,
                    rendered_png=cal_png,
                    audit=cal_audit,
                    pixel=cal_pix,
                    gateway_base_url=self.run.critic_gateway_url or self.run.gateway_url,
                    api_key=self.run.critic_api_key or self.run.api_key,
                    model_id=self.run.critic_model or self.run.model_name,
                    protocol=self.run.critic_protocol,
                    target_score=self.target_score,
                    diff_png=cal_diff if cal_diff.is_file() else None,
                )
            cal_rank = candidate_rank_key(
                validation_ok=True,
                audit=cal_audit,
                pixel=cal_pix,
                critique=cal_crit,
                round_idx=self.max_rounds + 1,
            )
            allow_cal = True
            cal_actions = None
            if self.run.joint_enabled:
                cal_actions = await self.run.check_interactions(
                    cal_preview_new, "calibrated", self.best_candidate["interaction"]
                )
                cal_item = self.run.joint_history[-1]
                allow_cal = bool(
                    not cal_item["lost"]
                    and cal_actions.get("initial_unchanged")
                    and (not _controls_verified(self.best_candidate["interaction"]) or _controls_verified(cal_actions))
                )
                cal_item.update(accepted=False, score=cal_rank[2])
            accepted = bool(
                allow_cal
                and cal_crit
                and cal_crit.available
                and cal_rank[:-1] > self.best_candidate["rank"][:-1]
                and cal_pix.available
                and cal_pix.pixel_score > best_pixel.pixel_score
            )
            self.score_candidate("calibrated", cal_pix, cal_crit, cal_rank[2], cal_actions, accepted)
            if accepted:
                if self.run.joint_enabled:
                    cal_item["accepted"] = True
                self.best_candidate = {
                    "interaction": cal_actions,
                    "round_idx": "calibrated",
                    "graph": self.best_candidate.get("graph"),
                    "measurements": cal_audit_measured,
                    "audit": cal_audit,
                    "pixel": cal_pix,
                    "critique": cal_crit,
                    "render_rel": ".context/v0_render_calibrated.png",
                    "rank": cal_rank,
                    "validation": cal_val,
                    "bundled_files": cal_bundled_files,
                    "files": cal_files,
                    "val_ms": self.best_candidate["val_ms"],
                    "overall_score": cal_rank[2],
                }
                self.rsi_rounds_log.append(
                    {
                        "round": "calibrated",
                        "validation_ok": True,
                        "rank": list(cal_rank),
                        "calibration": cal.to_dict(),
                        "audit": cal_audit.to_dict(),
                        "pixel": cal_pix.to_dict(),
                        "critique": cal_crit.to_dict() if cal_crit else None,
                    }
                )
                await self.run.emit(
                    "validate",
                    "success",
                    f"Layer 3 CSS 微调增益 +{cal.gain:.2f}% → 综合保真度 {cal_rank[2]:.1f}%",
                    sanitize_text("；".join(cal.changes[:6]), 400),
                    cal.elapsed_ms,
                )
            else:
                # Revert if calibrated candidate did not strictly improve overall rank
                _restore_rsi_files(self.run.workdir, self.best_candidate["files"])
        else:
            _restore_rsi_files(self.run.workdir, self.best_candidate["files"])

    async def report_selection(self) -> None:
        if self.best_candidate["round_idx"] == "calibrated":
            self.run.new_session_id = None
        review = self.best_candidate["critique"]
        verified = bool(
            review
            and review.available
            and self.best_candidate["pixel"]
            and self.best_candidate["pixel"].available
            and self.best_candidate["audit"].hard_constraints_ok
        )
        passed = verified and review.converged and self.best_candidate["overall_score"] >= self.target_score
        if self.run.joint_enabled:
            passed = passed and _controls_verified(self.best_candidate.get("interaction"))
        selected = self.best_candidate["round_idx"]
        label = "微调版" if selected == "calibrated" else f"第 {selected} 轮"
        verdict = "已达标" if passed else ("未达标" if verified else "未通过完整质检")
        self.run.rsi_stage = f"{label} · {verdict}"
        if verified:
            self.run.rsi_stage += f" {self.best_candidate['overall_score']:.1f}%"
        await self.run.emit(
            "validate",
            "success",
            f"择优保留{label} · {verdict}",
            f"评分 {self.best_candidate['overall_score']:.1f} / 目标 {self.target_score}，准备保存。"
            + (review.summary if review and review.available else "缺少独立评审，分数仅供参考。"),
            0,
        )
        if self.best_candidate.get("graph"):
            try:
                final_graph = self.best_candidate["graph"].export()
                final_graph.update(selected_round=selected, measured=self.best_candidate.get("measurements", []))
                atomic_write_text(
                    self.run.workdir / ".context" / "v0_layers.json",
                    json.dumps(final_graph, ensure_ascii=False, allow_nan=False),
                )
            except Exception:
                logger.warning("Selected layer trace unavailable")
        # Save full RSI audit report inside .context/
        try:
            atomic_write_text(
                self.run.workdir / ".context" / "v0_rsi_report.json",
                json.dumps(
                    {
                        "run_id": self.run.run_id,
                        "viewport": f"{self.run.viewport_width}x{self.run.viewport_height}",
                        "max_rounds": self.max_rounds,
                        "target_score": self.target_score,
                        "selected_round": self.best_candidate["round_idx"] if self.best_candidate else None,
                        "selected_score": self.best_candidate["overall_score"] if self.best_candidate else None,
                        "passed_target": passed,
                        "selected_render": self.best_candidate["render_rel"],
                        "review_complete": verified,
                        "rounds": self.rsi_rounds_log,
                        "joint_rounds": self.run.joint_history,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
            )
        except Exception:
            logger.exception("Could not persist RSI report for %s", self.run.run_id)

        self.run.preserve_sources = True
        self.run.target_reached = passed
        self.run.selected_fidelity = self.best_candidate["overall_score"]
        sync_workdir_assets_to_project_crops(self.run.user_ldap, self.run.project_id, self.run.workdir)
        self.run.selected_actions = self.best_candidate.get("interaction")
        self.run.validation = self.best_candidate["validation"]
        self.run.bundled_files = self.best_candidate["bundled_files"]
        self.run.val_ms = self.best_candidate["val_ms"]


run_manager = ConcurrentRunManager()
