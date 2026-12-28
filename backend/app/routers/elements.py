"""Manage reusable elements and their associated assets."""

from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models import SharedElement, utcnow
from app.routers.serializers import serialize_element
from app.schemas import (
    ElementCreate,
    ElementOut,
    ElementUpdate,
    ElementUploadOut,
    UserInfo,
)
from app.storage import (
    get_nas_element_image_path,
    get_nas_element_image_variant_path,
    get_nas_element_svg_path,
    save_immutable_element_image,
)

router = APIRouter()
mutation_router = APIRouter()


# ---------------------------------------------------------------------------
# US-03: Shared Element Library CRUD + Immutable Hash Image Pool
# ---------------------------------------------------------------------------
@router.get("/api/elements", response_model=list[ElementOut])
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
    return [serialize_element(e, user.ldap_username) for e in items]


@router.post("/api/elements/upload", response_model=ElementUploadOut)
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


@router.get("/api/elements/assets/{image_hash}.png")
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


@router.get("/api/elements/assets/{image_hash}.svg")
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


@router.post("/api/elements", response_model=ElementOut, status_code=status.HTTP_201_CREATED)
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
    return serialize_element(el, user.ldap_username)


@mutation_router.put("/api/elements/{element_id}", response_model=ElementOut)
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
    return serialize_element(el, user.ldap_username)


@mutation_router.delete("/api/elements/{element_id}")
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
