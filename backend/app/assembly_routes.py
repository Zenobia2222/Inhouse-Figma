"""Assembly workbench endpoints."""
import asyncio
import json
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette.sse import EventSourceResponse

from app import storage
from app.assembly_discussion import (
    SnapshotTools, discussion, encode, plan_out, public_sources, save_payload, supersede, validate_plan,
)
from app.auth import get_current_user
from app.database import get_db
from app.models import (
    AssemblyMessage, AssemblyPlan, AssemblySession, Project, ProjectPage, ProjectVersion, utcnow,
)
from app.run_manager import run_manager
from app.schemas import PageOut, UserInfo

router = APIRouter(prefix="/api", tags=["assembly"])
DB = Annotated[AsyncSession, Depends(get_db)]
User = Annotated[UserInfo, Depends(get_current_user)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class Sources(BaseModel):
    source_page_ids: list[str]
    expected_revision: int | None = None


class Message(BaseModel):
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    references: list[dict] = Field(default_factory=list)


class Rename(BaseModel):
    title: Title | None = None
    expected_revision: int


class Confirm(BaseModel):
    expected_revision: int
    idempotency_key: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    page_name: Title | None = None


async def lock_project(db, user, project_id):
    # First statement is a write, so SQLite also serializes read/check/write.
    # PostgreSQL locks only this project. No lock is held during LLM calls.
    result = await db.execute(update(Project).where(
        Project.id == project_id, Project.owner_ldap == user.ldap_username
    ).values(updated_at=Project.updated_at).execution_options(synchronize_session=False))
    if not result.rowcount:
        raise HTTPException(404, "项目或装配会话不存在")


async def owned_session(db, user, sid):
    await lock_project(db, user, select(AssemblySession.project_id).where(
        AssemblySession.id == sid, AssemblySession.owner_ldap == user.ldap_username
    ).scalar_subquery())
    return await db.scalar(select(AssemblySession).where(AssemblySession.id == sid))


async def owned_plan(db, user, pid):
    sid = select(AssemblyPlan.session_id).where(AssemblyPlan.id == pid).scalar_subquery()
    session = await owned_session(db, user, sid)
    return session, await db.get(AssemblyPlan, pid)


def editable(session, revision=None):
    if session.status == "archived" or session.active_turn_id:
        raise HTTPException(409, "会话已归档或正在讨论")
    if revision is not None and session.revision != revision:
        raise HTTPException(409, "版本已变化，请刷新")


def ready(session, plan, revision):
    editable(session, revision)
    if plan.status != "ready" or plan.revision != revision:
        raise HTTPException(409, "计划已失效或已确认")


def page_out(page):
    return PageOut.model_validate(page, from_attributes=True)


def message_out(m):
    return dict(id=m.id, session_id=m.session_id, seq=m.seq, role=m.role, content=m.content,
                references=json.loads(m.references_json), tool_trace=json.loads(m.tool_trace_json),
                status=m.status, plan_id=m.plan_id, created_at=m.created_at)


def session_out(s, snapshots):
    return dict(id=s.id, project_id=s.project_id, workbench_page_id=s.workbench_page_id,
                status=s.status, revision=s.revision, active_turn_id=s.active_turn_id,
                context_fingerprint=s.context_fingerprint, source_snapshots=snapshots,
                created_at=s.created_at, updated_at=s.updated_at)


async def available(db, project_id):
    rows = await db.execute(select(ProjectPage, ProjectVersion).outerjoin(ProjectVersion, (
        (ProjectVersion.project_id == ProjectPage.project_id) &
        (ProjectVersion.page_id == ProjectPage.id) &
        (ProjectVersion.version_num == ProjectPage.current_version)
    )).where(ProjectPage.project_id == project_id, ProjectPage.page_type == "screen",
             ProjectPage.current_version >= 1).order_by(ProjectPage.sort_order, ProjectPage.created_at))
    return {p.id: (p, v) for p, v in rows}


async def workbench(db, user, project_id, reset):
    await lock_project(db, user, project_id)
    sessions = list(await db.scalars(select(AssemblySession).where(
        AssemblySession.project_id == project_id, AssemblySession.owner_ldap == user.ldap_username,
        AssemblySession.status != "archived").order_by(AssemblySession.created_at.desc())))
    if reset:
        for old in sessions:
            editable(old)
            old.status = "archived"
            await supersede(db, old.id)
    if reset or not sessions:
        flow = await db.scalar(select(ProjectPage).where(
            ProjectPage.project_id == project_id, ProjectPage.page_type == "flow"))
        if not flow:
            flow = ProjectPage(project_id=project_id, name="联调原型", slug="flow",
                               page_type="flow", sort_order=9999)
            db.add(flow)
            await db.flush()
        session = AssemblySession(project_id=project_id, owner_ldap=user.ldap_username,
                                  workbench_page_id=flow.id)
        db.add(session)
        await db.flush()
    else:
        session = sessions[0]
    sources = await available(db, project_id)
    messages = await db.scalars(select(AssemblyMessage).where(
        AssemblyMessage.session_id == session.id).order_by(AssemblyMessage.seq))
    plan = await db.scalar(select(AssemblyPlan).where(
        AssemblyPlan.session_id == session.id).order_by(AssemblyPlan.revision.desc()).limit(1))
    result = dict(messages=[message_out(m) for m in messages], latest_plan=plan_out(plan) if plan else None,
                  available_sources=[page_out(p) for p, _ in sources.values()])
    await db.commit()
    snapshots = public_sources(json.loads(session.source_snapshots_json))
    for sp in snapshots:
        page, version = sources.get(sp["page_id"], (None, None))
        sp["upstream_changed"] = await asyncio.to_thread(
            storage.check_source_snapshot_drift, session.owner_ldap, project_id, sp,
            page.current_version if page else 0, version.id if version else None)
    return dict(session=session_out(session, snapshots), **result)


@router.get("/projects/{project_id}/assembly-sessions/active")
async def active(project_id: str, db: DB, user: User):
    return await workbench(db, user, project_id, False)


@router.post("/projects/{project_id}/assembly-sessions")
async def new_session(project_id: str, db: DB, user: User):
    return await workbench(db, user, project_id, True)


@router.put("/assembly-sessions/{session_id}/sources")
async def select_sources(session_id: str, body: Sources, db: DB, user: User):
    session = await owned_session(db, user, session_id)
    editable(session, body.expected_revision)
    sources = await available(db, session.project_id)
    specs = []
    for page_id in body.source_page_ids:
        page, version = sources.get(page_id, (None, None))
        if not page or not version:
            raise HTTPException(400, "请选择当前项目中已有版本的屏幕页")
        specs.append(dict(page_id=page.id, name=page.name, slug=page.slug, version_num=page.current_version,
                          version_id=version.id, referenced_hashes=version.referenced_hashes))
    try:
        snapshots, fingerprint = await asyncio.to_thread(
            storage.freeze_assembly_source_snapshots, session.owner_ldap, session.project_id, session.id, specs)
    except (ValueError, OSError) as exc:
        raise HTTPException(409, "无法冻结源页，请检查源文件和资产") from exc
    session.source_snapshots_json = encode(snapshots)
    session.context_fingerprint = fingerprint
    session.status = "draft"
    session.revision += 1
    await supersede(db, session.id)
    await db.commit()
    discussion.bus.publish(session.id, "plan.invalidated", revision=session.revision)
    return dict(session=session_out(session, [dict(sp, upstream_changed=False) for sp in public_sources(snapshots)]))


@router.post("/assembly-sessions/{session_id}/messages")
async def send_message(session_id: str, body: Message, db: DB, user: User):
    session = await owned_session(db, user, session_id)
    editable(session)
    if not json.loads(session.source_snapshots_json):
        raise HTTPException(409, "请先选择源页")
    last = await db.scalar(select(func.max(AssemblyMessage.seq)).where(AssemblyMessage.session_id == session_id))
    seq = (last or 0) + 1
    question = AssemblyMessage(session_id=session_id, seq=seq, role="user", content=body.content,
                               references_json=encode(body.references))
    answer = AssemblyMessage(session_id=session_id, seq=seq + 1, role="assistant", status="running")
    db.add_all([question, answer])
    await db.flush()
    session.active_turn_id = answer.id
    await db.commit()
    discussion.start(session_id, answer.id)
    return dict(turn_id=answer.id, user_message=message_out(question), assistant_message=message_out(answer),
                session_revision=session.revision)


@router.get("/assembly-sessions/{session_id}/stream")
async def stream(session_id: str, db: DB, user: User, after_seq: int = Query(0, ge=0),
                 last_event_id: int | None = Header(None)):
    found = await db.scalar(select(AssemblySession.id).join(Project).where(
        AssemblySession.id == session_id, AssemblySession.owner_ldap == user.ldap_username,
        Project.owner_ldap == user.ldap_username))
    if not found:
        raise HTTPException(404, "会话不存在")
    await db.rollback()

    async def events():
        async for event in discussion.bus.subscribe(session_id, max(after_seq, last_event_id or 0)):
            yield dict(id=str(event["seq"]), event=event["type"], data=encode(event))

    return EventSourceResponse(events())


@router.patch("/assembly-plans/{plan_id}")
async def rename(plan_id: str, body: Rename, db: DB, user: User):
    session, plan = await owned_plan(db, user, plan_id)
    ready(session, plan, body.expected_revision)
    if body.title:
        save_payload(plan, dict(json.loads(plan.plan_json), title=body.title))
        session.revision += 1
        plan.revision = session.revision
    await db.commit()
    return plan_out(plan)


@router.post("/assembly-plans/{plan_id}/confirm")
async def confirm(plan_id: str, body: Confirm, db: DB, user: User):
    session, plan = await owned_plan(db, user, plan_id)
    if plan.status == "confirmed" and plan.idempotency_key == body.idempotency_key:
        return dict(page_id=plan.target_page_id, run_id=plan.run_id, plan_id=plan.id, already_confirmed=True)
    ready(session, plan, body.expected_revision)
    if await db.scalar(select(AssemblyPlan.id).where(AssemblyPlan.idempotency_key == body.idempotency_key)):
        raise HTTPException(409, "幂等键已使用")
    try:
        snapshots = json.loads(plan.source_snapshots_json)
        if snapshots != json.loads(session.source_snapshots_json):
            raise ValueError("快照已变更")
        await asyncio.to_thread(SnapshotTools(session, snapshots).verify)
        payload = validate_plan(json.loads(plan.plan_json), snapshots)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        raise HTTPException(409, "冻结快照或方案不完整，请重新选择源页") from exc
    name = body.page_name or payload["title"]
    pages = list(await db.scalars(select(ProjectPage).where(ProjectPage.project_id == session.project_id)))
    used = {p.slug.lower() for p in pages}
    base = storage.slugify_page_name(name)[:54]
    slug, suffix = base, 2
    while slug.lower() in used:
        slug = f"{base}_{suffix}"
        suffix += 1
    order = max((p.sort_order for p in pages if p.page_type == "screen"), default=-1) + 1
    if order >= 9999:
        raise HTTPException(409, "工作台前没有可用的页面排序位置")
    page = ProjectPage(project_id=session.project_id, name=name, slug=slug, page_type="screen",
                       origin_kind="assembly", sort_order=order)
    try:
        db.add(page)
        await db.flush()
        run = await run_manager.prepare_assembly_run_in_tx(
            db=db, user_ldap=session.owner_ldap, project_id=session.project_id, page_id=page.id,
            assembly_plan_id=plan.id, frozen_snapshots=snapshots, assembly_plan_payload=payload)
        plan.status = session.status = "confirmed"
        plan.idempotency_key = body.idempotency_key
        plan.confirmed_at = utcnow()
        plan.target_page_id, plan.run_id = page.id, run.id
        session.revision += 1
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(409, "确认冲突，请刷新后重试") from exc
    except Exception:
        await db.rollback()
        raise
    await db.refresh(page)
    return dict(page_id=page.id, run_id=run.id, plan_id=plan.id, page=page_out(page), already_confirmed=False)

