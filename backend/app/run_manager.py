from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import time
from datetime import datetime, timezone
from typing import AsyncIterator, Literal, Optional

from fastapi import HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.commit_suggester import fallback_suggest_from_prompt, schedule_ai_commit_suggestion
from app.crypto import decrypt_api_key
from app.database import async_session_factory
from app.models import MasterGoBundle, Project, ProjectDesign, ProjectPage, ProjectVersion, Run, RunEvent, SharedElement, UserSetting, utcnow
from app.mastergo_pipeline import get_nas_mastergo_bundle_dir
from app.mastergo_preflight import run_mastergo_preflight
from app.runners import AgentRunContext, get_agent_runner
from app.runners.base import CardStatus, CardType
from app.sanitizer import humanize_error, sanitize_text
from app.schemas import StandardTraceEvent
from app.storage import (
    atomic_write_text,
    clear_workdir_mastergo_context,
    commit_html_to_nas_version,
    commit_workspace_src_to_nas_version,
    archive_nas_version_snapshot,
    get_nas_deconstruct_asset_path,
    get_nas_version_src_dir,
    has_modular_workspace_sources,
    prepare_flow_source_snapshot,
    prepare_run_element_snapshot,
    resolve_project_asset_image_path,
    restore_workdir_from_version,
    sync_baseline_to_workdir,
    sync_workdir_assets_to_project_crops,
)
from app.validator import bundle_local_workspace_html, validate_html_artifact

logger = logging.getLogger(__name__)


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
    project_design_count: int,
    run_reference_count: int,
    baseline_version: int,
    has_modular_src: bool,
) -> Literal["single_page", "multi_screen"]:
    """Phase 4 Dual-Track auto-routing (Design Spec 1.1):
    Enable multi_screen if ANY of the 4 conditions holds; otherwise keep Phase 3 single_page.
    """
    if (
        project_design_count >= 2
        or run_reference_count >= 2
        or (baseline_version > 0 and run_reference_count >= 1)
        or has_modular_src
    ):
        return "multi_screen"
    return "single_page"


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
        self._slot_lock = asyncio.Lock()
        self._active_slots: int = 0
        self._seq_counters: dict[str, int] = {}
        self._seq_locks: dict[str, asyncio.Lock] = {}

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
            await db.execute(
                update(Run)
                .where(Run.status == "running")
                .values(
                    status="failed",
                    error_code="SERVER_RESTARTED",
                    error_message_safe="服务重启，进行中的任务已安全终止并自动保留上一版本。",
                    finished_at=now,
                )
            )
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
        target_components: Optional[list[dict]] = None,
        page_id: Optional[str] = None,
        source_page_ids: Optional[list[str]] = None,
        mastergo_bundle_id: Optional[str] = None,
    ) -> Run:
        # 1. Verify project ownership & resolve target ProjectPage
        proj = await db.get(Project, project_id)
        if not proj or proj.owner_ldap != user_ldap:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="项目不存在或无访问权限")

        pages_res = await db.execute(
            select(ProjectPage)
            .where(ProjectPage.project_id == project_id)
            .order_by(ProjectPage.sort_order.asc(), ProjectPage.created_at.asc())
        )
        all_pages = list(pages_res.scalars().all())
        if not all_pages:
            default_screen = ProjectPage(
                project_id=project_id,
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
                project_id=project_id,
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
        if page_id:
            target_page = next((pg for pg in all_pages if pg.id == page_id), None)
            if not target_page:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="页面不存在或不属于当前项目")
        else:
            target_page = screen_pages[0] if screen_pages else all_pages[0]
        is_primary_screen = target_page.id == primary_screen_id

        clean_mg_bundle_id = (mastergo_bundle_id or "").strip() or None
        mg_bundle: Optional[MasterGoBundle] = None
        if clean_mg_bundle_id:
            # Conflict matrix (422)
            if mode in ("revise", "redesign"):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="MasterGo 快照仅支持首次生成 V1，不支持 revise 或 redesign 模式。",
                )
            if base_version is not None and base_version > 0:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="MasterGo 快照不允许指定非零 base_version。",
                )
            if source_page_ids:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="MasterGo 快照不允许同时传入 source_page_ids。",
                )
            if target_components:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="MasterGo 快照不允许同时传入 target_components。",
                )
            if reference_image_hashes:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="MasterGo 快照不允许同时传入多张 reference_image_hashes。",
                )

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
                or mg_bundle.project_id != project_id
                or mg_bundle.page_id != target_page.id
                or mg_bundle.user_ldap != user_ldap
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
            if mode == "auto":
                mode = "create"
            auto_match_elements = False
            viewport_width = mg_bundle.canvas_width
            viewport_height = mg_bundle.canvas_height
            reference_image_hash = mg_bundle.reference_image_hash

        if mode == "redesign":
            if target_page.page_type != "screen" or target_page.current_version != 1:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="从零重构仅在页面只有有效 V1 时可用；生成 V2 或更高版本后将无法再次启动。",
                )
            if reference_image_hash:
                try:
                    reference_source = get_nas_deconstruct_asset_path(
                        user_ldap, project_id, "sources", reference_image_hash.strip().lower()
                    )
                except ValueError as exc:
                    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="设计稿原图 Hash 无效") from exc
                if not reference_source.exists():
                    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="设计稿原图文件不存在，请重新挂载")

        # Validate flow source_page_ids if provided
        clean_source_page_ids: list[str] = []
        source_page_specs: list[dict] = []
        if target_page.page_type == "flow" and source_page_ids:
            by_pid = {pg.id: pg for pg in screen_pages}
            seen_sp: set[str] = set()
            for sp_id in source_page_ids:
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

        # 2. Resolve per-user BYOK API Key (US-11 / AC-21) before taking any lock
        user_setting = await db.get(UserSetting, user_ldap)
        if user_setting and user_setting.api_key_encrypted:
            try:
                resolved_api_key = decrypt_api_key(user_setting.api_key_encrypted)
            except ValueError as exc:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"API_KEY_REQUIRED: {exc}")
        elif settings.require_byok:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="API_KEY_REQUIRED: 请先在右上角配置您的个人 API Key 后再生成",
            )
        else:
            resolved_api_key = settings.llm_api_key

        # 3. Resolve effective base_version (Focus-as-baseline, US-06 / AC-10)
        effective_baseline = target_page.baseline_version if base_version is None else base_version
        build_baseline = 0 if mode == "redesign" else effective_baseline
        if effective_baseline > 0:
            ver_check = await db.execute(
                select(ProjectVersion).where(
                    ProjectVersion.page_id == target_page.id,
                    ProjectVersion.version_num == effective_baseline,
                )
            )
            if not ver_check.scalar_one_or_none():
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"指定的基线版本 V{effective_baseline} 不存在",
                )

        # 4. Resolve selected / auto-matched shared elements + project-private deconstructed assets
        supports_vision = True
        raw_private = list(private_assets or [])

        validated_private: list[dict] = []
        for idx, pa in enumerate(raw_private):
            crop_hash = str(pa.get("crop_hash") or "").strip().lower()
            try:
                crop_path = get_nas_deconstruct_asset_path(user_ldap, project_id, "crops", crop_hash)
            except ValueError:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="非法的私有图元裁片 Hash")
            if not crop_path.exists():
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="部分私有图元裁片文件不存在，请重新裁切")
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
                    "image_url": f"/api/projects/{project_id}/deconstruct/assets/crops/{crop_hash}.png",
                    "auto_matched": False,
                }
            )

        selected_elements: list[SharedElement] = []
        was_auto_matched = False
        if element_ids:
            res = await db.execute(
                select(SharedElement).where(
                    SharedElement.id.in_(element_ids),
                    SharedElement.is_deleted == False,  # noqa: E712
                )
            )
            by_id = {e.id: e for e in res.scalars().all()}
            for eid in element_ids:
                if eid in by_id:
                    selected_elements.append(by_id[eid])
        elif auto_match_elements and not validated_private:
            res = await db.execute(
                select(SharedElement).where(SharedElement.is_deleted == False)  # noqa: E712
            )
            matched = self._auto_match_elements(prompt, list(res.scalars().all()), max_pick=3)
            if matched:
                selected_elements = matched
                was_auto_matched = True

        # Load per-project kind overrides saved during deconstruct finalize-kinds (never mutates shared library)
        kind_overrides: dict[str, str] = {}
        try:
            crops_dir = get_nas_deconstruct_asset_path(user_ldap, project_id, "crops", "0" * 64).parent
            override_file = crops_dir.parent / "kind_overrides.json"
            if override_file.exists():
                loaded_ov = json.loads(override_file.read_text(encoding="utf-8"))
                if isinstance(loaded_ov, dict):
                    kind_overrides = {
                        str(k): ("texture" if str(v).lower() == "texture" else "control")
                        for k, v in loaded_ov.items()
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
        all_snapshots = shared_snapshots + validated_private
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
            for idx, tc in enumerate(target_components or [], start=1)
        ]
        persisted_snapshots = all_snapshots + target_snapshots
        if reference_image_hash and target_page.page_type != "flow":
            reference_hash = reference_image_hash.strip().lower()
            persisted_snapshots.insert(
                0,
                {
                    "element_id": f"reference_{reference_hash[:12]}",
                    "source": "reference_design",
                    "name": "设计稿原图",
                    "category": "设计稿参考",
                    "description": "本次重建的唯一视觉标准；已挂载到 CC 构建上下文并供 Read 查看。",
                    "image_hash": reference_hash,
                    "image_url": f"/api/projects/{project_id}/deconstruct/assets/sources/{reference_hash}.png",
                    "auto_matched": False,
                }
            )

        # 5. ATOMIC compare-and-swap page mutex lock FIRST so duplicate clicks never burn global slots
        run = Run(
            project_id=project_id,
            page_id=target_page.id,
            user_ldap=user_ldap,
            prompt=prompt.strip(),
            mode=mode,
            element_ids=json.dumps([e.id for e in selected_elements], ensure_ascii=False),
            element_snapshots_json=json.dumps(persisted_snapshots, ensure_ascii=False),
            source_page_ids_json=json.dumps(clean_source_page_ids, ensure_ascii=False),
            mastergo_bundle_id=clean_mg_bundle_id,
            baseline_version=effective_baseline,
            status="running",
        )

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
                    MasterGoBundle.project_id == project_id,
                    MasterGoBundle.page_id == target_page.id,
                    MasterGoBundle.user_ldap == user_ldap,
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
                .where(Project.id == project_id)
                .values(is_running=True, active_run_id=run.id, updated_at=utcnow())
            )

        # 6. Non-blocking global concurrency slot check (AC-22: fast 429 TOO_MANY_REQUESTS)
        async with self._slot_lock:
            if self._active_slots >= settings.max_concurrent_runs:
                await db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"TOO_MANY_REQUESTS: 当前并发请求已达上限（{settings.max_concurrent_runs}），请稍后重试",
                )
            self._active_slots += 1

        try:
            db.add(run)
            await db.commit()
            await db.refresh(run)
        except Exception:
            await db.rollback()
            async with self._slot_lock:
                self._active_slots = max(0, self._active_slots - 1)
            raise

        # Prepare runtime snapshot parameters: per-user BYOK settings override root .env defaults
        from app.harness import clean_gateway_url, parse_harness

        configured_engine = settings.protoforge_runner_engine
        if configured_engine == "auto":
            engine_type = "codex_cli" if clean_mg_bundle_id else "cc_cli"
        else:
            engine_type = configured_engine
        gateway_url = (
            clean_gateway_url(user_setting.gateway_base_url if user_setting else None)
            or settings.llm_gateway_base_url
        )
        temperature: Optional[float] = 0.4
        if engine_type == "codex_cli":
            protocol = "openai-responses"
            if configured_engine == "auto":
                model_name = (settings.codex_model_id or "GPT-6.3-Astra").strip()
            else:
                model_name = (
                    (user_setting.preferred_model if user_setting and user_setting.preferred_model else None)
                    or settings.codex_model_id
                    or "GPT-6.3-Astra"
                ).strip()
            allowed_tools = ""
            max_tokens = 32768
            timeout_seconds = settings.run_timeout_seconds
            harness_opts = {}
        else:
            harness = parse_harness(user_setting.harness_json if user_setting else None)
            protocol = "anthropic-messages"
            model_name = (
                (user_setting.preferred_model if user_setting and user_setting.preferred_model else None)
                or settings.locked_model_id
                or "claude-sonnet-4-6"
            ).strip()
            allowed_tools = (harness.gen_allowed_tools or settings.agent_allowed_tools or "Read,Write,Edit,Glob,Grep").strip()
            max_tokens = harness.gen_max_output_tokens
            timeout_seconds = harness.gen_timeout_seconds
            harness_opts = {
                "file_layout": harness.gen_file_layout,
                "early_stop": harness.gen_early_stop,
                "thinking_tokens": harness.gen_thinking_tokens,
                "small_model": harness.gen_small_model.strip(),
                "extra_prompt": harness.gen_extra_prompt,
            }

        elem_dicts = [
            {
                "element_id": item["element_id"],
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

        des_count_res = await db.execute(
            select(func.count(ProjectDesign.id)).where(ProjectDesign.page_id == target_page.id)
        )
        project_design_count = int(des_count_res.scalar_one() or 0)

        # Resolve Phase 4 multi-reference design metadata from current page's designs pool
        raw_ref_hashes: list[str] = []
        if reference_image_hash:
            raw_ref_hashes.append(reference_image_hash.strip().lower())
        for h in (reference_image_hashes or []):
            hs = (h or "").strip().lower()
            if hs and hs not in raw_ref_hashes:
                raw_ref_hashes.append(hs)

        resolved_reference_images: list[dict] = []
        if raw_ref_hashes:
            des_res = await db.execute(
                select(ProjectDesign).where(
                    ProjectDesign.project_id == project_id,
                    ProjectDesign.image_hash.in_(raw_ref_hashes),
                )
            )
            name_by_hash = {d.image_hash.lower(): d.name for d in des_res.scalars().all()}
            for idx, h in enumerate(raw_ref_hashes, start=1):
                resolved_reference_images.append(
                    {"image_hash": h, "name": name_by_hash.get(h) or f"设计稿 {idx}"}
                )

        _ = profile_id
        task = asyncio.create_task(
            self._execute_run_background(
                run_id=run.id,
                project_id=project_id,
                user_ldap=user_ldap,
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
                reference_image_hash=reference_image_hash,
                reference_images=resolved_reference_images,
                engine_type=engine_type,
                protocol=protocol,
                model_name=model_name,
                gateway_url=gateway_url,
                api_key=resolved_api_key,
                allowed_tools=allowed_tools,
                supports_vision=supports_vision,
                max_tokens=max_tokens,
                timeout_seconds=timeout_seconds,
                temperature=temperature,
                mode=mode,
                viewport_width=viewport_width,
                viewport_height=viewport_height,
                profile_id="",
                plugin_dir=None,
                profile_skill_prompt="",
                harness_opts=harness_opts,
                target_components=list(target_components or []),
                project_design_count=project_design_count,
                mastergo_bundle_id=clean_mg_bundle_id,
            ),
            name=f"proto-run-{run.id}",
        )
        self._tasks[run.id] = task
        return run

    async def cancel_run(self, db: AsyncSession, user_ldap: str, run_id: str) -> bool:
        run = await db.get(Run, run_id)
        if not run or run.user_ldap != user_ldap:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="任务不存在或无权限操作")
        task = self._tasks.get(run_id)
        if task and not task.done():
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
        project_design_count: int = 0,
        page_id: Optional[str] = None,
        page_type: str = "screen",
        is_primary_screen: bool = True,
        source_page_specs: Optional[list[dict]] = None,
        mastergo_bundle_id: Optional[str] = None,
    ) -> None:
        self._seq_counters[run_id] = 0
        self._seq_locks[run_id] = asyncio.Lock()
        logger.info(
            "Run started: run_id=%s project_id=%s page_id=%s mode=%s model=%s",
            run_id, project_id, page_id, mode, model_name,
        )

        last_assistant_summary = ""

        async def emit(
            card_type: CardType,
            card_status: CardStatus,
            title: str,
            detail: str = "",
            duration_ms: int = 0,
        ) -> None:
            nonlocal last_assistant_summary
            if card_type == "thinking" and (detail or title):
                last_assistant_summary = (detail or title)[:400]
            await self._append_event(run_id, card_type, card_status, title, detail, duration_ms)

        final_status = "failed"
        error_code: Optional[str] = None
        error_safe: Optional[str] = None
        error_detail: Optional[str] = None
        new_version_num: Optional[int] = None
        new_session_id: Optional[str] = session_id
        workdir = None

        try:
            # Step 1: Sync baseline from NAS to fixed local SSD workdir + snapshot elements & flow source pages
            build_baseline = baseline_version if build_baseline_version is None else build_baseline_version
            workdir = sync_baseline_to_workdir(user_ldap, project_id, build_baseline, page_id=page_id)
            mounted_source_pages: list[dict] = []
            inherited_asset_hashes: list[str] = []
            if page_type == "flow" and source_page_specs and page_id:
                mounted_source_pages, inherited_asset_hashes = prepare_flow_source_snapshot(
                    user_ldap, project_id, page_id, source_page_specs
                )
            manifest_path, manifest = prepare_run_element_snapshot(
                user_ldap,
                project_id,
                run_id,
                elem_dicts,
                reference_image_hash=reference_image_hash,
                reference_images=reference_images,
                page_id=page_id,
                source_pages=mounted_source_pages or None,
                inherited_asset_hashes=inherited_asset_hashes or None,
                mastergo_bundle_id=mastergo_bundle_id,
            )
            kind_by_eid = {
                str(it.get("element_id") or ""): (
                    "texture" if str(it.get("element_kind") or "").lower() == "texture" else "control"
                )
                for it in elem_dicts
            }
            if isinstance(manifest.get("elements"), list):
                for entry in manifest["elements"]:
                    if isinstance(entry, dict):
                        eid = str(entry.get("element_id") or "")
                        entry["element_kind"] = kind_by_eid.get(eid, "control")
                atomic_write_text(manifest_path, json.dumps(manifest, ensure_ascii=False, indent=2))
            from pathlib import Path as _Path
            user_home_dir = _Path(settings.cc_home_root) / user_ldap
            user_home_dir.mkdir(parents=True, exist_ok=True)

            modular_src_present = has_modular_workspace_sources(workdir)
            run_ref_count = len(manifest.get("reference_images") or []) or (1 if manifest.get("reference_image_path") else 0)
            generation_mode = (
                "multi_screen"
                if page_type == "flow"
                else determine_generation_mode(
                    project_design_count=project_design_count,
                    run_reference_count=run_ref_count,
                    baseline_version=build_baseline,
                    has_modular_src=modular_src_present,
                )
            )

            ctx = AgentRunContext(
                run_id=run_id,
                project_id=project_id,
                user_ldap=user_ldap,
                project_dir=workdir,
                prompt=prompt,
                session_id=None if mode == "redesign" else session_id,
                baseline_version=build_baseline,
                pending_revert_note=pending_revert_note,
                elements_manifest=manifest,
                protocol=protocol,
                model_name=model_name,
                gateway_base_url=gateway_url,
                api_key=api_key,
                allowed_tools=allowed_tools,
                supports_vision=supports_vision,
                max_tokens=max_tokens,
                temperature=temperature,
                timeout_seconds=timeout_seconds,
                max_steps=settings.max_agent_steps,
                mode=mode,
                viewport_width=viewport_width,
                viewport_height=viewport_height,
                profile_id=profile_id,
                plugin_dir=plugin_dir,
                profile_skill_prompt=profile_skill_prompt,
                user_home_dir=user_home_dir,
                target_components=list(target_components or []),
                page_id=page_id or "",
                page_type="flow" if page_type == "flow" else "screen",
                generation_mode=generation_mode,
                project_design_count=project_design_count,
                has_modular_src=modular_src_present,
                mastergo_bundle_id=mastergo_bundle_id,
                **(harness_opts or {}),
            )

            runner = get_agent_runner(engine_type)

            # Step 2: Execute AgentRunner under hard timeout
            new_session_id = await asyncio.wait_for(
                runner.run(ctx, emit),
                timeout=timeout_seconds,
            )

            # Step 3: PF-003 HTML Artifact Validation Gate before committing to NAS
            val_start = time.monotonic()
            index_file = workdir / "index.html"
            if not index_file.exists():
                error_code = "ARTIFACT_INVALID"
                raise ValueError("HTML 校验未通过：工作区未产出 index.html 文件，已自动保留上一版本。")

            raw_html = index_file.read_text(encoding="utf-8", errors="replace")
            bundled_html, bundled_files = bundle_local_workspace_html(raw_html, workdir)

            # Sync newly generated/split assets in workdir/assets/ back into project NAS crops/
            synced_assets = sync_workdir_assets_to_project_crops(user_ldap, project_id, workdir)
            if synced_assets:
                logger.info(
                    "Synced %d workdir asset(s) to project crops: run_id=%s project_id=%s",
                    synced_assets,
                    run_id,
                    project_id,
                )

            # Phase 5: MasterGo hard preflight gate BEFORE validate_html_artifact
            if mastergo_bundle_id:
                mg_bundle_dir = get_nas_mastergo_bundle_dir(user_ldap, project_id, mastergo_bundle_id)
                preflight = run_mastergo_preflight(
                    bundled_html,
                    asset_resolver=lambda h: resolve_project_asset_image_path(user_ldap, project_id, h),
                    bundle_index_path=mg_bundle_dir / "index.json",
                    reference_image_hash=reference_image_hash,
                    canvas_width=viewport_width,
                    canvas_height=viewport_height,
                    user_prompt=prompt,
                )
                if not preflight.ok:
                    error_code = "ARTIFACT_INVALID"
                    reason = "；".join(preflight.errors)
                    await emit(
                        "validate",
                        "error",
                        "MasterGo V1 前置门禁未通过，已阻断提交并回滚",
                        sanitize_text(reason, 1200),
                        int((time.monotonic() - val_start) * 1000),
                    )
                    raise ValueError(f"MasterGo 前置门禁失败：{reason}")

            validation = validate_html_artifact(
                bundled_html,
                asset_resolver=lambda h: resolve_project_asset_image_path(user_ldap, project_id, h),
            )
            val_ms = int((time.monotonic() - val_start) * 1000)

            if not validation.ok:
                error_code = "ARTIFACT_INVALID"
                reason = "；".join(validation.errors)
                await emit(
                    "validate",
                    "error",
                    "HTML 合法性与无外链校验未通过，已触发自动回滚",
                    sanitize_text(reason, 1200),
                    val_ms,
                )
                raise ValueError(f"HTML 校验失败：{reason}（系统已自动保留上一版本完好）")

            # Step 4: Commit a new monotonic version, or replace the only active V1 for redesign.
            async with async_session_factory() as db:
                if mode == "redesign":
                    next_ver = 1
                elif page_id:
                    max_ver_res = await db.execute(
                        select(func.coalesce(func.max(ProjectVersion.version_num), 0)).where(
                            ProjectVersion.page_id == page_id
                        )
                    )
                    next_ver = int(max_ver_res.scalar_one()) + 1
                else:
                    max_ver_res = await db.execute(
                        select(func.coalesce(func.max(ProjectVersion.version_num), 0)).where(
                            ProjectVersion.project_id == project_id
                        )
                    )
                    next_ver = int(max_ver_res.scalar_one()) + 1

                if mode == "redesign":
                    archive_nas_version_snapshot(
                        user_ldap, project_id, 1, f"redesign_{run_id}", page_id=page_id
                    )
                nas_path = commit_html_to_nas_version(
                    user_ldap, project_id, next_ver, validation.normalized_html, page_id=page_id
                )
                if has_modular_workspace_sources(workdir):
                    commit_workspace_src_to_nas_version(user_ldap, project_id, next_ver, workdir, page_id=page_id)
                elif mode == "redesign":
                    old_src = get_nas_version_src_dir(user_ldap, project_id, next_ver, page_id=page_id)
                    if old_src.exists():
                        shutil.rmtree(old_src, ignore_errors=True)
                    if not bundled_files:
                        index_file.write_text(validation.normalized_html, encoding="utf-8")
                elif not bundled_files:
                    index_file.write_text(validation.normalized_html, encoding="utf-8")

                fallback_suggestion = fallback_suggest_from_prompt(prompt, mode)
                if mode == "redesign":
                    ver_res = await db.execute(
                        select(ProjectVersion).where(
                            ProjectVersion.page_id == page_id,
                            ProjectVersion.version_num == 1,
                        )
                    )
                    ver_row = ver_res.scalar_one()
                    ver_row.parent_version = 0
                    ver_row.nas_path = str(nas_path)
                    ver_row.referenced_hashes = json.dumps(validation.referenced_hashes)
                    ver_row.run_id = run_id
                    ver_row.prompt_summary = prompt[:180]
                    ver_row.commit_message = ""
                    ver_row.suggested_commit_message = fallback_suggestion
                else:
                    ver_row = ProjectVersion(
                        project_id=project_id,
                        page_id=page_id,
                        version_num=next_ver,
                        parent_version=baseline_version,
                        nas_path=str(nas_path),
                        referenced_hashes=json.dumps(validation.referenced_hashes),
                        run_id=run_id,
                        prompt_summary=prompt[:180],
                        suggested_commit_message=fallback_suggestion,
                    )
                    db.add(ver_row)
                await db.flush()
                committed_version_id = ver_row.id
                # Phase 5 (US-505): Explicitly reset session_id=None after MasterGo V1 commit
                # so V2+ edits start fresh from committed HTML and never revert to V1 design facts.
                persisted_session_id = None if mastergo_bundle_id else new_session_id
                if page_id:
                    await db.execute(
                        update(ProjectPage)
                        .where(ProjectPage.id == page_id)
                        .values(
                            session_id=persisted_session_id,
                            current_version=next_ver,
                            baseline_version=next_ver,
                            pending_revert_note=None,
                            updated_at=utcnow(),
                        )
                    )
                if is_primary_screen or not page_id:
                    await db.execute(
                        update(Project)
                        .where(Project.id == project_id)
                        .values(
                            session_id=persisted_session_id,
                            current_version=next_ver,
                            baseline_version=next_ver,
                            pending_revert_note=None,
                            updated_at=utcnow(),
                        )
                    )
                if mastergo_bundle_id:
                    await db.execute(
                        update(MasterGoBundle)
                        .where(MasterGoBundle.id == mastergo_bundle_id)
                        .values(state="CONSUMED", updated_at=utcnow())
                    )
                await db.commit()
                new_version_num = next_ver

            schedule_ai_commit_suggestion(
                version_id=committed_version_id,
                run_id=run_id,
                prompt=prompt,
                assistant_summary=last_assistant_summary,
                mode=mode,
                gateway_url=gateway_url,
                model_name=model_name,
                api_key=api_key,
            )

            bundle_note = (
                f"已自动内联打包 {', '.join(bundled_files)} 为单文件离线 HTML；"
                if bundled_files
                else ""
            )
            asset_note = (
                f"引用 {len(validation.referenced_hashes)} 个图元 PNG 资源"
                if validation.referenced_hashes
                else "纯内联单文件无外部依赖"
            )
            await emit(
                "validate",
                "success",
                f"HTML 校验通过，已原子落盘新版本 V{new_version_num}",
                f"{bundle_note}语法合法 + 零外链校验通过（{asset_note}），已持久化至 NAS 快照 V{new_version_num}。",
                val_ms,
            )
            final_status = "success"

        except asyncio.TimeoutError:
            final_status = "timeout"
            error_code = "AGENT_TIMEOUT"
            error_safe = f"AI 任务已超过 {timeout_seconds} 秒硬超时限制，进程已强杀并自动还原上一版本 V{baseline_version}。"
            error_detail = f"TimeoutError: exceeded {timeout_seconds}s hard timeout."
            await emit("validate", "error", "任务超时强杀，已自动还原上一版", error_safe, 0)
            restore_workdir_from_version(user_ldap, project_id, baseline_version, page_id=page_id)

        except asyncio.CancelledError:
            final_status = "cancelled"
            error_code = "CANCELLED"
            error_safe = f"任务已被用户主动中止，上一版本 V{baseline_version} 已完好保留。"
            error_detail = "Cancelled by user."
            await emit("validate", "error", "任务已中止，上一版本完好保留", error_safe, 0)
            restore_workdir_from_version(user_ldap, project_id, baseline_version, page_id=page_id)

        except Exception as exc:
            final_status = "failed"
            error_safe = humanize_error(exc)
            if error_code != "ARTIFACT_INVALID" and "并发数已达上限" in error_safe:
                error_code = "CONCURRENCY_LIMIT"
            else:
                error_code = error_code or "GATEWAY_ERROR"
            error_detail = sanitize_text(f"{type(exc).__name__}: {exc}", max_len=2000)
            logger.exception(
                "Run failed: run_id=%s project_id=%s page_id=%s code=%s error=%s",
                run_id, project_id, page_id, error_code, error_safe,
            )
            await emit("validate", "error", "任务执行失败，已自动回滚至上一版", error_safe, 0)
            try:
                restore_workdir_from_version(user_ldap, project_id, baseline_version, page_id=page_id)
            except Exception:
                logger.exception("Run rollback failed: run_id=%s project_id=%s", run_id, project_id)

        finally:
            if workdir is not None:
                try:
                    clear_workdir_mastergo_context(workdir)
                except Exception:
                    logger.exception("Failed to clean .context/mastergo for run_id=%s", run_id)
            if final_status == "success":
                logger.info(
                    "Run finished: run_id=%s project_id=%s page_id=%s status=%s version=%s",
                    run_id, project_id, page_id, final_status, new_version_num,
                )
            elif final_status != "failed":
                logger.warning(
                    "Run finished: run_id=%s project_id=%s page_id=%s status=%s error=%s",
                    run_id, project_id, page_id, final_status, error_safe,
                )
            async with self._slot_lock:
                self._active_slots = max(0, self._active_slots - 1)
            # Always release project mutex lock & persist run terminal status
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
                if page_id:
                    await db.execute(
                        update(ProjectPage)
                        .where(ProjectPage.id == page_id)
                        .values(
                            is_running=False,
                            active_run_id=None,
                            updated_at=now,
                        )
                    )
                if is_primary_screen or not page_id:
                    await db.execute(
                        update(Project)
                        .where(Project.id == project_id)
                        .values(
                            is_running=False,
                            active_run_id=None,
                            updated_at=now,
                        )
                    )
                if mastergo_bundle_id and final_status != "success":
                    await db.execute(
                        update(MasterGoBundle)
                        .where(
                            MasterGoBundle.id == mastergo_bundle_id,
                            MasterGoBundle.state == "GENERATING",
                        )
                        .values(state="READY", updated_at=now)
                    )
                await db.commit()

            # Notify all connected SSE tabs of terminal run state
            self.bus.publish(
                run_id,
                {
                    "event": "done",
                    "data": {
                        "run_id": run_id,
                        "status": final_status,
                        "result_version": new_version_num,
                        "error_message_safe": error_safe,
                    },
                },
            )
            self.bus.publish(run_id, None)
            self._tasks.pop(run_id, None)
            self._seq_counters.pop(run_id, None)
            self._seq_locks.pop(run_id, None)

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
                if not run:
                    yield {"event": "error", "data": json.dumps({"detail": "任务不存在"}, ensure_ascii=False)}
                    return

                rows = await db.execute(
                    select(RunEvent)
                    .where(RunEvent.run_id == run_id, RunEvent.seq > after_seq)
                    .order_by(RunEvent.seq.asc())
                )
                for row in rows.scalars().all():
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


run_manager = ConcurrentRunManager()
