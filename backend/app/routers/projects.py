"""Manage projects and resolve their default screen pages."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models import DeconstructJob, Project, ProjectPage, Run, SfsRun, utcnow
from app.routers.serializers import (
    serialize_project,
)
from app.schemas import (
    ProjectCreate,
    ProjectOut,
    ProjectRename,
    UserInfo,
)
from app.services.version_write_service import project_rw_lock
from app.storage import (
    delete_project_storage,
    get_project_workdir,
)

router = APIRouter()
delete_router = APIRouter()


async def ensure_project_pages(db: AsyncSession, proj: Project) -> list[ProjectPage]:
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


async def get_default_screen_page(db: AsyncSession, proj: Project) -> ProjectPage:
    pages = await ensure_project_pages(db, proj)
    for pg in pages:
        if pg.page_type == "screen":
            return pg
    return pages[0]


# ---------------------------------------------------------------------------
# US-02: Personal Workspace & Projects CRUD
# ---------------------------------------------------------------------------
@router.get("/api/projects", response_model=list[ProjectOut])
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
        pages = await ensure_project_pages(db, p)
        out.append(serialize_project(p, pages))
    return out


@router.post("/api/projects", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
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
    pages = await ensure_project_pages(db, proj)
    # Initialize fixed local SSD workdirs immediately
    get_project_workdir(user.ldap_username, proj.id)
    for pg in pages:
        get_project_workdir(user.ldap_username, proj.id, page_id=pg.id)
    return serialize_project(proj, pages)


@router.get("/api/projects/{project_id}", response_model=ProjectOut)
async def get_project(
    project_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj = await db.get(Project, project_id)
    if not proj or proj.owner_ldap != user.ldap_username:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="项目不存在或无访问权限")
    pages = await ensure_project_pages(db, proj)
    return serialize_project(proj, pages)


@router.patch("/api/projects/{project_id}", response_model=ProjectOut)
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
    pages = await ensure_project_pages(db, proj)
    return serialize_project(proj, pages)


@delete_router.delete("/api/projects/{project_id}")
async def delete_project(
    project_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    async with project_rw_lock(project_id).exclusive():
        proj = await db.get(Project, project_id, populate_existing=True)
        if not proj or proj.owner_ldap != user.ldap_username:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="项目不存在或无访问权限")
        running_page = select(ProjectPage.id).where(
            ProjectPage.project_id == project_id, ProjectPage.is_running.is_(True)
        ).exists()
        running_run = select(Run.id).where(Run.project_id == project_id, Run.status == "running").exists()
        running_sfs = select(SfsRun.id).where(SfsRun.project_id == project_id, SfsRun.status == "running").exists()
        running_job = select(DeconstructJob.id).where(
            DeconstructJob.project_id == project_id, DeconstructJob.status == "running"
        ).exists()
        if proj.is_running or await db.scalar(select(running_page | running_run | running_sfs | running_job)):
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
