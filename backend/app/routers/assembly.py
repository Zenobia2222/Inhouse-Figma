"""Project-owned assembly discussions and transactional confirmation."""

from __future__ import annotations

import asyncio
import json
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import Annotated
from weakref import WeakValueDictionary

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette.sse import EventSourceResponse

from app import storage
from app.auth import get_current_user
from app.database import get_db
from app.models import (
    AssemblyMessage,
    AssemblyPlan,
    AssemblySession,
    ProjectPage,
    ProjectVersion,
    new_id,
)
from app.routers.deps import require_owned_page, require_owned_project
from app.routers.projects import ensure_project_pages
from app.run_manager import resolve_run_credentials, run_manager
from app.schemas import AssemblyPlanPayload, AssemblySourceSnapshot, UserInfo
from app.services import assembly_discussion as discussion
from app.services.assembly_host import render_frozen_source_preview
from app.services.version_write_service import page_version_write_lock, project_rw_lock

router = APIRouter(prefix="/api")
DB = Annotated[AsyncSession, Depends(get_db)]
User = Annotated[UserInfo, Depends(get_current_user)]
Title = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


class Sources(BaseModel):
    source_page_ids: list[str] = Field(max_length=8)


class Message(BaseModel):
    content: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32000)
    ]
    references: list[dict] = Field(default_factory=list)


class Rename(BaseModel):
    expected_revision: int
    title: Title


class Confirm(BaseModel):
    expected_revision: int
    idempotency_key: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)
    ]
    page_name: Title | None = None


@asynccontextmanager
async def _project(db, user, pid):
    # Serialize workbench mutations per project in the single-worker runtime.
    await db.rollback()
    async with locks.setdefault(pid, asyncio.Lock()), project_rw_lock(pid).shared():
        yield await require_owned_project(db, pid, user)


async def _owned(db, user, sid):
    session = await db.get(AssemblySession, sid, populate_existing=True)
    if not session or session.owner_ldap != user.ldap_username:
        raise HTTPException(404, "会话不存在")
    project, page = await require_owned_page(db, session.workbench_page_id, user)
    if project.id != session.project_id or page.page_type != "flow":
        raise HTTPException(404, "工作台不存在")
    return session


@asynccontextmanager
async def _locked(db, user, *, sid=None, plan_id=None):
    if plan_id:
        sid = await db.scalar(
            select(AssemblyPlan.session_id).where(AssemblyPlan.id == plan_id)
        )
    if not sid:
        raise HTTPException(404, "会话不存在")
    pid = (await _owned(db, user, sid)).project_id
    async with _project(db, user, pid):
        session = await _owned(db, user, sid)
        if session.project_id != pid:
            raise HTTPException(404, "会话不存在")
        plan = (
            await db.get(AssemblyPlan, plan_id, populate_existing=True)
            if plan_id
            else None
        )
        if plan_id and (not plan or plan.session_id != sid):
            raise HTTPException(404, "计划不存在")
        yield session, plan


def _editable(session, plan=None, revision=None):
    if session.status != "draft" or session.active_turn_id:
        raise HTTPException(409, "会话已结束或正在讨论")
    if plan and (
        plan.status != "ready"
        or revision != plan.revision
        or revision != session.revision
    ):
        raise HTTPException(409, "计划已变更，请刷新")


async def _sources(db, pid):
    latest = (
        select(func.max(ProjectVersion.version_num))
        .where(
            ProjectVersion.page_id == ProjectPage.id,
            ProjectVersion.project_id == pid,
            ProjectVersion.is_deleted.is_(False),
        )
        .correlate(ProjectPage)
        .scalar_subquery()
    )
    rows = await db.execute(
        select(ProjectPage, ProjectVersion)
        .join(ProjectVersion, ProjectVersion.page_id == ProjectPage.id)
        .where(
            ProjectPage.project_id == pid,
            ProjectPage.page_type == "screen",
            ProjectVersion.project_id == pid,
            ProjectVersion.is_deleted.is_(False),
            ProjectVersion.version_num == latest,
        )
        .order_by(ProjectPage.sort_order)
        .execution_options(populate_existing=True)
    )
    return {
        pg.id: dict(
            page_id=pg.id,
            name=pg.name,
            slug=pg.slug,
            origin_kind=pg.origin_kind,
            version_id=v.id,
            version_num=v.version_num,
            nas_path=v.nas_path,
            referenced_hashes=json.loads(v.referenced_hashes or "[]"),
        )
        for pg, v in rows
    }


def _plan(plan):
    if not plan:
        return None
    try:
        payload = AssemblyPlanPayload.model_validate_json(plan.plan_json)
    except ValueError:
        return None
    return dict(
        id=plan.id,
        session_id=plan.session_id,
        status=plan.status,
        revision=plan.revision,
        plan_hash=plan.plan_hash,
        target_page_id=plan.target_page_id,
        run_id=plan.run_id,
        **payload.model_dump(),
    )


async def _is_v2_session_compatible(db: AsyncSession, session: AssemblySession) -> bool:
    """Detect legacy v1 draft sessions whose snapshots or plans lack v2 contracts."""
    try:
        raw_snaps = json.loads(session.source_snapshots_json or "[]")
        if not isinstance(raw_snaps, list):
            return False
        for snap in raw_snaps:
            if not isinstance(snap, dict):
                return False
            if not snap.get("nas_path") or not snap.get("version_id") or not snap.get("snapshot_dir"):
                return False
            if not (Path(snap["snapshot_dir"]) / "published.html").is_file():
                return False
    except (ValueError, OSError):
        return False

    latest_plan = await db.scalar(
        select(AssemblyPlan)
        .where(AssemblyPlan.session_id == session.id)
        .order_by(AssemblyPlan.revision.desc())
        .limit(1)
    )
    if latest_plan and _plan(latest_plan) is None:
        return False
    return True


async def _state(db, session):
    sources = await _sources(db, session.project_id)
    snapshots = []
    for snap in json.loads(session.source_snapshots_json):
        current = sources.get(snap["page_id"], {})
        changed = storage.check_source_snapshot_drift(
            session.owner_ldap,
            session.project_id,
            snap,
            current.get("version_num", 0),
            current.get("version_id", ""),
            current.get("nas_path", ""),
            current_is_deleted=not current,
        )
        snapshots.append(
            dict(
                AssemblySourceSnapshot.model_validate(snap).model_dump(),
                upstream_changed=changed,
            )
        )
    messages = await db.scalars(
        select(AssemblyMessage)
        .where(AssemblyMessage.session_id == session.id)
        .order_by(AssemblyMessage.seq)
    )
    plan = await db.scalar(
        select(AssemblyPlan)
        .where(AssemblyPlan.session_id == session.id)
        .order_by(AssemblyPlan.revision.desc())
        .limit(1)
    )
    return dict(
        session=dict(
            id=session.id,
            project_id=session.project_id,
            workbench_page_id=session.workbench_page_id,
            revision=session.revision,
            status=session.status,
            active_turn_id=session.active_turn_id,
            source_snapshots=snapshots,
        ),
        messages=[
            dict(
                id=m.id,
                seq=m.seq,
                role=m.role,
                content=m.content,
                status=m.status,
                plan_id=m.plan_id,
                references=json.loads(m.references_json or "[]"),
                tool_trace=json.loads(m.tool_trace_json or "[]"),
            )
            for m in messages
        ],
        latest_plan=_plan(plan),
        available_sources=[
            {
                k: v
                for k, v in source.items()
                if k not in ("nas_path", "referenced_hashes")
            }
            for source in sources.values()
        ],
    )


async def _active(db, user, pid, reset):
    async with _project(db, user, pid) as project:
        session = await db.scalar(
            select(AssemblySession).where(
                AssemblySession.project_id == pid,
                AssemblySession.owner_ldap == user.ldap_username,
                AssemblySession.status == "draft",
            )
        )
        invalidated = None
        if session and not reset and not await _is_v2_session_compatible(db, session):
            session.status = "archived"
            session.active_turn_id = None
            await discussion.invalidate(db, session.id)
            session = None
        if session and reset:
            _editable(session)
            session.status = "archived"
            if await discussion.invalidate(db, session.id):
                invalidated = session.id
            session = None
        if not session:
            pages = await ensure_project_pages(db, project)
            flow = next(p for p in pages if p.page_type == "flow")
            session = AssemblySession(
                project_id=pid, owner_ldap=user.ldap_username, workbench_page_id=flow.id
            )
            db.add(session)
            await db.commit()
            if invalidated:
                discussion.bus.publish(invalidated, "plan.invalidated")
        return await _state(db, session)


@router.get("/projects/{project_id}/assembly-sessions/active")
async def active(project_id: str, db: DB, user: User):
    return await _active(db, user, project_id, False)


@router.post("/projects/{project_id}/assembly-sessions")
async def reset(project_id: str, db: DB, user: User):
    return await _active(db, user, project_id, True)


@router.put("/assembly-sessions/{session_id}/sources")
async def sources(session_id: str, body: Sources, db: DB, user: User):
    async with (
        _locked(db, user, sid=session_id) as (session, _),
        AsyncExitStack() as stack,
    ):
        _editable(session)
        ids = body.source_page_ids
        for iid in sorted(set(ids)):
            await stack.enter_async_context(page_version_write_lock(iid))
        available = await _sources(db, session.project_id)
        if set(ids) - available.keys():
            raise HTTPException(400, "源页不可用")
        try:
            snapshots, fingerprint = storage.freeze_assembly_source_snapshots(
                session.owner_ldap,
                session.project_id,
                session.id,
                [available[i] for i in ids],
            )
        except (OSError, ValueError) as exc:
            raise HTTPException(409, "无法冻结源页或资源") from exc
        session.source_snapshots_json = json.dumps(snapshots)
        session.context_fingerprint = fingerprint
        session.revision += 1
        replaced = await discussion.invalidate(db, session.id)
        await db.commit()
        if replaced:
            discussion.bus.publish(
                session_id, "plan.invalidated", revision=session.revision
            )
        return await _state(db, session)


@router.get(
    "/assembly-sessions/{session_id}/sources/{instance_id}/preview",
    response_class=HTMLResponse,
)
async def preview(session_id: str, instance_id: str, db: DB, user: User):
    session = await _owned(db, user, session_id)
    for snap in json.loads(session.source_snapshots_json):
        if snap["source_instance_id"] == instance_id:
            return render_frozen_source_preview(
                Path(snap["snapshot_dir"]),
                lambda h: storage.resolve_project_asset_image_path(
                    session.owner_ldap, session.project_id, h
                ),
                referenced_hashes=snap["asset_hashes"],
            )
    raise HTTPException(404, "源页不存在")


@router.post("/assembly-sessions/{session_id}/messages", status_code=202)
async def messages(session_id: str, body: Message, db: DB, user: User):
    async with _locked(db, user, sid=session_id) as (session, _):
        _editable(session)
        if not json.loads(session.source_snapshots_json):
            raise HTTPException(409, "请先选择源页")
        setting, key = await resolve_run_credentials(db, session.owner_ldap)
        seq = (
            await db.scalar(
                select(func.max(AssemblyMessage.seq)).where(
                    AssemblyMessage.session_id == session.id
                )
            )
            or 0
        ) + 1
        turn = new_id("amsg")
        session.active_turn_id = turn
        user_msg = AssemblyMessage(
            session_id=session.id,
            seq=seq,
            role="user",
            content=body.content,
            references_json=json.dumps(body.references, ensure_ascii=False),
        )
        asst_msg = AssemblyMessage(
            id=turn,
            session_id=session.id,
            seq=seq + 1,
            role="assistant",
            content="",
            status="running",
        )
        db.add_all([user_msg, asst_msg])
        await db.commit()
        discussion.start_turn(session_id, turn, setting, key)
        return dict(
            turn_id=turn,
            session_id=session_id,
            user_message=dict(
                id=user_msg.id,
                seq=user_msg.seq,
                role=user_msg.role,
                content=user_msg.content,
                status=user_msg.status,
                plan_id=None,
                references=body.references,
                tool_trace=[],
            ),
            assistant_message=dict(
                id=asst_msg.id,
                seq=asst_msg.seq,
                role=asst_msg.role,
                content="",
                status="running",
                plan_id=None,
                references=[],
                tool_trace=[],
            ),
        )


@router.get("/assembly-sessions/{session_id}/stream")
async def stream(
    session_id: str,
    db: DB,
    user: User,
    after_seq: int = Query(0, ge=0),
    last_event_id: int | None = Header(None),
):
    await _owned(db, user, session_id)
    await db.rollback()
    return EventSourceResponse(
        discussion.bus.stream(session_id, max(after_seq, last_event_id or 0))
    )


@router.patch("/assembly-plans/{plan_id}")
async def rename(plan_id: str, body: Rename, db: DB, user: User):
    async with _locked(db, user, plan_id=plan_id) as (session, plan):
        _editable(session, plan, body.expected_revision)
        payload = AssemblyPlanPayload.model_validate_json(plan.plan_json)
        payload.title = body.title
        plan.plan_json, plan.plan_hash = discussion.encode_plan(payload)
        session.revision += 1
        plan.revision = session.revision
        await db.commit()
        return _plan(plan)


def _verify_snapshots(session, plan):
    snapshots = json.loads(plan.source_snapshots_json)
    if not snapshots or session.source_snapshots_json != plan.source_snapshots_json:
        raise HTTPException(409, "源页已变更")
    try:
        for snapshot in snapshots:
            root = Path(snapshot["snapshot_dir"])
            if (
                not (root / "published.html").is_file()
                or storage.compute_dir_content_digest(root)
                != snapshot["content_digest"]
            ):
                raise ValueError("Incomplete snapshot")
            for h in snapshot["asset_hashes"]:
                if not storage.resolve_project_asset_image_path(
                    session.owner_ldap, session.project_id, h
                ).is_file():
                    raise ValueError("Missing asset")
    except (ValueError, OSError) as exc:
        raise HTTPException(409, "冻结快照不完整") from exc


@router.post("/assembly-plans/{plan_id}/confirm")
async def confirm(plan_id: str, body: Confirm, db: DB, user: User):
    async with _locked(db, user, plan_id=plan_id) as (session, plan):
        if plan.status == "confirmed" and plan.idempotency_key == body.idempotency_key:
            return dict(
                page_id=plan.target_page_id,
                run_id=plan.run_id,
                plan_id=plan.id,
                already_confirmed=True,
            )
        _editable(session, plan, body.expected_revision)
        page_id = new_id("pg")
        async with page_version_write_lock(page_id):
            _verify_snapshots(session, plan)
            order = await db.scalar(
                select(func.max(ProjectPage.sort_order)).where(
                    ProjectPage.project_id == session.project_id,
                    ProjectPage.page_type == "screen",
                )
            )
            page = ProjectPage(
                id=page_id,
                project_id=session.project_id,
                origin_kind="assembly",
                page_type="screen",
                name=body.page_name or json.loads(plan.plan_json)["title"],
                slug="assembly_" + page_id,
                sort_order=(order or 0) + 1,
            )
            try:
                await run_manager.confirm_assembly(
                    db, session, plan, page, body.idempotency_key
                )
            except IntegrityError as exc:
                raise HTTPException(409, "确认键已使用或页面冲突") from exc
            return dict(
                page_id=page_id,
                run_id=plan.run_id,
                plan_id=plan.id,
                already_confirmed=False,
            )
