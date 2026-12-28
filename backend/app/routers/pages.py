"""Manage project pages and organize page requirements."""

from __future__ import annotations

import httpx
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.interaction_doc import (
    OrganizeRequirements,
    RequirementSection,
    organize_requirements,
)
from app.models import Project, ProjectPage, Run, SfsRun, UserSetting, utcnow
from app.routers.deps import require_owned_page, require_owned_project
from app.routers.projects import ensure_project_pages
from app.routers.serializers import (
    serialize_page,
)
from app.routers.settings import (
    decrypt_main_key,
    effective_locked_model,
    resolve_gateway,
)
from app.schemas import (
    PageCreate,
    PageOut,
    PageRename,
    UserInfo,
)
from app.services.version_write_service import page_version_write_lock, project_rw_lock
from app.storage import (
    delete_page_storage,
    get_project_workdir,
    slugify_page_name,
)

router = APIRouter()
interaction_router = APIRouter()


# ---------------------------------------------------------------------------
# Phase 4 v2.0: Project Pages CRUD (1 Project -> N Screen Pages + 1 Flow Page)
# ---------------------------------------------------------------------------
@router.get("/api/projects/{project_id}/pages", response_model=list[PageOut])
async def list_project_pages(
    project_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj = await require_owned_project(db, project_id, user)
    pages = await ensure_project_pages(db, proj)
    return [serialize_page(pg) for pg in pages]


@router.post("/api/projects/{project_id}/pages", response_model=PageOut, status_code=status.HTTP_201_CREATED)
async def create_project_page(
    project_id: str,
    body: PageCreate,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj = await require_owned_project(db, project_id, user)
    pages = await ensure_project_pages(db, proj)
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
    return serialize_page(new_pg)


@router.patch("/api/pages/{page_id}", response_model=PageOut)
async def rename_page(
    page_id: str,
    body: PageRename,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj, pg = await require_owned_page(db, page_id, user)
    if pg.page_type == "flow":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="联调原型名称固定，不支持重命名")
    pg.name = body.name.strip()
    pg.updated_at = utcnow()
    proj.updated_at = utcnow()
    await db.commit()
    await db.refresh(pg)
    return serialize_page(pg)


@router.delete("/api/pages/{page_id}")
async def delete_page(
    page_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj, _ = await require_owned_page(db, page_id, user)
    pid, owner = proj.id, proj.owner_ldap
    async with project_rw_lock(pid).shared(), page_version_write_lock(page_id):
        pg = await db.get(ProjectPage, page_id, populate_existing=True)
        if not pg or pg.project_id != pid:
            raise HTTPException(status_code=404, detail="页面不存在")
        if pg.page_type == "flow":
            raise HTTPException(status_code=400, detail="联调原型不可删除")
        running = select(Run.id).where(Run.page_id == page_id, Run.status == "running").exists()
        sfs = select(SfsRun.id).where(SfsRun.page_id == page_id, SfsRun.status == "running").exists()
        if pg.is_running or await db.scalar(select(running | sfs)):
            raise HTTPException(status_code=409, detail="当前页面有 AI 任务运行中，无法删除")

        # Serialize the last-screen check across concurrent deletions, including SQLite.
        await db.execute(update(Project).where(Project.id == pid).values(updated_at=utcnow()))
        screens = (await db.scalars(
            select(ProjectPage)
            .where(ProjectPage.project_id == pid, ProjectPage.page_type == "screen")
            .order_by(ProjectPage.sort_order, ProjectPage.created_at)
            .execution_options(populate_existing=True)
            .limit(2)
        )).all()
        if len(screens) <= 1:
            raise HTTPException(status_code=400, detail="项目至少保留 1 个单页，无法删除最后一个页面")
        if screens[0].id == page_id:
            primary = screens[1]
            await db.execute(update(Project).where(Project.id == pid).values(
                current_version=primary.current_version, baseline_version=primary.baseline_version,
                session_id=primary.session_id, pending_revert_note=primary.pending_revert_note,
            ))
        await db.delete(pg)
        await db.commit()
        delete_page_storage(owner, pid, page_id)
    return {"ok": True, "deleted_id": page_id}


@interaction_router.post("/api/pages/{page_id}/interaction-sections", response_model=list[RequirementSection])
async def organize_page_requirements(
    page_id: str,
    body: OrganizeRequirements,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await require_owned_page(db, page_id, user)
    setting = await db.get(UserSetting, user.ldap_username)
    key = decrypt_main_key(setting)
    if not key:
        raise HTTPException(status_code=400, detail="请先配置模型密钥")
    model = (setting.preferred_model if setting else None) or effective_locked_model()
    gateway = resolve_gateway(setting)
    await db.rollback()
    try:
        return await organize_requirements(body, gateway, model, key)
    except (TimeoutError, httpx.TimeoutException) as exc:
        raise HTTPException(status_code=504, detail="AI 整理超时") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="模型服务暂时不可用") from exc
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise HTTPException(status_code=502, detail="AI 整理结果未通过完整性检查") from exc
