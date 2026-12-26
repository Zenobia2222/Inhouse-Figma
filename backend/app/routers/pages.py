from __future__ import annotations

import httpx
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.interaction_doc import (
    OrganizeRequirements,
    RequirementSection,
    organize_requirements,
)
from app.models import ProjectPage, UserSetting, utcnow
from app.routers.deps import _require_owned_page, _require_owned_project
from app.routers.projects import _ensure_project_pages
from app.routers.serializers import (
    _serialize_page,
)
from app.routers.settings import (
    _decrypt_main_key,
    _effective_locked_model,
    _resolve_gateway,
)
from app.schemas import (
    PageCreate,
    PageOut,
    PageRename,
    UserInfo,
)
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
    proj = await _require_owned_project(db, project_id, user)
    pages = await _ensure_project_pages(db, proj)
    return [_serialize_page(pg) for pg in pages]


@router.post("/api/projects/{project_id}/pages", response_model=PageOut, status_code=status.HTTP_201_CREATED)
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


@router.patch("/api/pages/{page_id}", response_model=PageOut)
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


@router.delete("/api/pages/{page_id}")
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


@interaction_router.post("/api/pages/{page_id}/interaction-sections", response_model=list[RequirementSection])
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
