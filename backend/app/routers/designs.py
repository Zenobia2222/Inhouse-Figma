"""Manage design assets and their version history through the API."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.deconstruct import (
    normalize_design_image,
)
from app.models import ProjectDesign
from app.routers.deps import require_owned_page, require_owned_project
from app.routers.projects import get_default_screen_page
from app.routers.serializers import (
    serialize_project_design,
)
from app.schemas import (
    ProjectDesignOut,
    ProjectDesignRename,
    UserInfo,
)
from app.storage import (
    atomic_write_bytes,
    get_nas_deconstruct_asset_path,
)

project_router = APIRouter()
page_router = APIRouter()


@project_router.get("/api/projects/{project_id}/designs", response_model=list[ProjectDesignOut])
async def list_project_designs(
    project_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await require_owned_project(db, project_id, user)
    res = await db.execute(
        select(ProjectDesign)
        .where(ProjectDesign.project_id == project_id)
        .order_by(ProjectDesign.sort_order.asc(), ProjectDesign.created_at.asc())
    )
    return [serialize_project_design(d) for d in res.scalars().all()]


@project_router.post("/api/projects/{project_id}/designs", response_model=list[ProjectDesignOut], status_code=status.HTTP_201_CREATED)
async def upload_project_designs(
    project_id: str,
    files: list[UploadFile] = File(...),
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    project = await require_owned_project(db, project_id, user)
    default_page = await get_default_screen_page(db, project)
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
    return [serialize_project_design(d) for d in created]


@project_router.get("/api/projects/{project_id}/designs/{design_id}/image")
async def get_project_design_image(
    project_id: str,
    design_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await require_owned_project(db, project_id, user)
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


@project_router.patch("/api/projects/{project_id}/designs/{design_id}", response_model=ProjectDesignOut)
async def rename_project_design(
    project_id: str,
    design_id: str,
    body: ProjectDesignRename,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await require_owned_project(db, project_id, user)
    design = await db.get(ProjectDesign, design_id)
    if not design or design.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="设计稿不存在")
    design.name = body.name.strip()
    await db.commit()
    await db.refresh(design)
    return serialize_project_design(design)


@project_router.delete("/api/projects/{project_id}/designs/{design_id}")
async def delete_project_design(
    project_id: str,
    design_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await require_owned_project(db, project_id, user)
    design = await db.get(ProjectDesign, design_id)
    if not design or design.project_id != project_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="设计稿不存在")
    await db.delete(design)
    await db.commit()
    return {"ok": True, "deleted_id": design_id}


@page_router.get("/api/pages/{page_id}/designs", response_model=list[ProjectDesignOut])
async def list_page_designs(
    page_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, pg = await require_owned_page(db, page_id, user)
    res = await db.execute(
        select(ProjectDesign)
        .where(ProjectDesign.page_id == pg.id)
        .order_by(ProjectDesign.sort_order.asc(), ProjectDesign.created_at.asc())
    )
    return [serialize_project_design(d) for d in res.scalars().all()]


@page_router.post("/api/pages/{page_id}/designs", response_model=list[ProjectDesignOut], status_code=status.HTTP_201_CREATED)
async def upload_page_designs(
    page_id: str,
    files: list[UploadFile] = File(...),
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj, pg = await require_owned_page(db, page_id, user)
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
    return [serialize_project_design(d) for d in created]


@page_router.get("/api/pages/{page_id}/designs/{design_id}/image")
async def get_page_design_image(
    page_id: str,
    design_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj, pg = await require_owned_page(db, page_id, user)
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


@page_router.patch("/api/pages/{page_id}/designs/{design_id}", response_model=ProjectDesignOut)
async def rename_page_design(
    page_id: str,
    design_id: str,
    body: ProjectDesignRename,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, pg = await require_owned_page(db, page_id, user)
    design = await db.get(ProjectDesign, design_id)
    if not design or design.page_id != pg.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="设计稿不存在")
    design.name = body.name.strip()
    await db.commit()
    await db.refresh(design)
    return serialize_project_design(design)


@page_router.delete("/api/pages/{page_id}/designs/{design_id}")
async def delete_page_design(
    page_id: str,
    design_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, pg = await require_owned_page(db, page_id, user)
    design = await db.get(ProjectDesign, design_id)
    if not design or design.page_id != pg.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="设计稿不存在")
    await db.delete(design)
    await db.commit()
    return {"ok": True, "deleted_id": design_id}
