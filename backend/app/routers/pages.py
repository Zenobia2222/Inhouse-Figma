"""Manage project pages and organize page requirements."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import httpx
from fastapi import APIRouter, Body, Depends, HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.interaction_doc import (
    OrganizeRequirements,
    RequirementSection,
    organize_requirements,
)
from app.models import (
    Project,
    ProjectPage,
    ProjectVersion,
    Run,
    SfsRun,
    UserSetting,
    utcnow,
)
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
    PageDuplicate,
    PageOut,
    PageRename,
    UserInfo,
)
from app.services.version_write_service import (
    page_version_write_lock,
    project_rw_lock,
    version_write,
)
from app.storage import (
    atomic_write_text,
    copy_tree_filtered,
    delete_page_storage,
    get_nas_version_root,
    get_project_workdir,
    read_nas_version_html,
    slugify_page_name,
    sync_baseline_to_workdir,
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


@router.post("/api/pages/{page_id}/duplicate", response_model=PageOut, status_code=status.HTTP_201_CREATED)
async def duplicate_page(
    page_id: str,
    body: Optional[PageDuplicate] = Body(default=None),
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Clone a screen page's latest alive snapshot into a new branch page without affecting the mainline."""
    proj, _ = await require_owned_page(db, page_id, user)
    pid, owner = proj.id, proj.owner_ldap

    source_html: Optional[str] = None
    source_hashes = "[]"
    source_ver_num = 0
    source_src_dir: Optional[Path] = None

    async with project_rw_lock(pid).shared(), page_version_write_lock(page_id):
        pg = await db.get(ProjectPage, page_id, populate_existing=True)
        if not pg or pg.project_id != pid:
            raise HTTPException(status_code=404, detail="页面不存在")
        if pg.page_type == "flow":
            raise HTTPException(status_code=400, detail="联调原型不支持复制")
        if pg.is_running:
            raise HTTPException(status_code=409, detail="当前页面有 AI 任务运行中，请等待完成后再复制")

        source_name = pg.name
        pages = await ensure_project_pages(db, proj)
        screen_pages = [p for p in pages if p.page_type == "screen"]
        used_slugs = {p.slug for p in pages}
        used_names = {p.name for p in screen_pages}
        next_order = max((p.sort_order for p in screen_pages), default=-1) + 1

        requested_name = (body.name or "").strip() if body else ""
        if requested_name:
            new_name = requested_name[:80]
        else:
            candidate = f"{source_name[:72]} (副本)"
            copy_idx = 2
            while candidate in used_names:
                suffix = f" (副本 {copy_idx})"
                candidate = f"{source_name[: 80 - len(suffix)]}{suffix}"
                copy_idx += 1
            new_name = candidate

        base_slug = slugify_page_name(new_name, fallback=f"page_{len(screen_pages) + 1}")
        slug = base_slug
        slug_idx = 2
        while slug in used_slugs:
            slug = f"{base_slug}_{slug_idx}"
            slug_idx += 1

        latest_ver = await db.scalar(
            select(ProjectVersion)
            .where(
                ProjectVersion.page_id == page_id,
                ProjectVersion.is_deleted.is_(False),
            )
            .order_by(ProjectVersion.version_num.desc())
            .limit(1)
        )
        if latest_ver is not None:
            try:
                source_html = read_nas_version_html(
                    owner, pid, latest_ver.version_num, page_id=page_id, nas_path=latest_ver.nas_path
                )
            except FileNotFoundError as exc:
                raise HTTPException(status_code=404, detail="源页面最新快照文件缺失，无法复制") from exc
            source_hashes = latest_ver.referenced_hashes or "[]"
            source_ver_num = latest_ver.version_num
            maybe_src = (
                get_nas_version_root(
                    owner, pid, latest_ver.version_num, page_id=page_id, nas_path=latest_ver.nas_path
                )
                / "src"
            )
            if maybe_src.is_dir():
                source_src_dir = maybe_src

        new_pg = ProjectPage(
            project_id=pid,
            name=new_name,
            slug=slug,
            page_type="screen",
            sort_order=next_order,
        )
        db.add(new_pg)
        await db.execute(update(Project).where(Project.id == pid).values(updated_at=utcnow()))
        await db.commit()
        await db.refresh(new_pg)

    if source_html is not None:
        async with version_write(db, owner, pid, new_pg.id) as (row, locked_pg, _undo):
            assert locked_pg is not None
            atomic_write_text(Path(row.nas_path), source_html)
            if source_src_dir is not None and source_src_dir.is_dir():
                copy_tree_filtered(
                    source_src_dir,
                    get_nas_version_root(owner, pid, row.version_num, page_id=new_pg.id, nas_path=row.nas_path) / "src",
                )
            row.parent_version = 0
            row.referenced_hashes = source_hashes
            row.prompt_summary = f"复制自页面「{source_name}」V{source_ver_num}"[:500]
            row.suggested_commit_message = f"复制自「{source_name}」V{source_ver_num}"[:240]
            locked_pg.current_version = locked_pg.baseline_version = row.version_num
            locked_pg.updated_at = utcnow()
            sync_baseline_to_workdir(owner, pid, row.version_num, page_id=new_pg.id, nas_path=row.nas_path)
        await db.refresh(new_pg)
    else:
        get_project_workdir(owner, pid, page_id=new_pg.id)

    return serialize_page(new_pg)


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
