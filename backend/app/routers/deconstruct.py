from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from pathlib import Path
from typing import Literal

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import design_library_routes
from app.auth import get_current_user
from app.config import settings
from app.crypto import decrypt_api_key
from app.database import get_db
from app.deconstruct import (
    crop_design_regions,
    extract_components_via_vision,
)
from app.harness import parse_harness, resolve_deconstruct
from app.models import (
    ProjectDesign,
    SharedElement,
    UserSetting,
    utcnow,
)
from app.routers.deps import _require_owned_project
from app.routers.serializers import (
    _serialize_element,
)
from app.schemas import (
    CroppedAssetOut,
    DeconstructCropOut,
    DeconstructCropRequest,
    DeconstructExtractOut,
    DeconstructExtractRequest,
    DeconstructFinalizeKindsRequest,
    DeconstructImageOut,
    DeconstructItemOut,
    DeconstructPromoteRequest,
    ElementOut,
    UserInfo,
)
from app.storage import (
    atomic_write_bytes,
    atomic_write_text,
    get_nas_deconstruct_asset_path,
    get_nas_element_image_path,
    normalize_design_png,
    resolve_reference_design_path,
)

logger = logging.getLogger("app.main")

finalize_router = APIRouter()
router = APIRouter()


@finalize_router.post("/api/projects/{project_id}/deconstruct/finalize-kinds")
async def finalize_deconstruct_element_kinds(
    project_id: str,
    body: DeconstructFinalizeKindsRequest,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Record user's chosen `element_kind` for linked shared elements in the current project's
    deconstruct session:
    - If a shared element currently has `element_kind IS None`, finalize it once in DB.
    - If it already has a non-null `element_kind`, NEVER overwrite the shared library row;
      only persist the per-project override so the current page rebuild honors the user's choice.
    """
    await _require_owned_project(db, project_id, user)
    overrides: dict[str, str] = {}
    finalized_ids: list[str] = []
    if body.items:
        ids = [it.element_id for it in body.items]
        res = await db.execute(
            select(SharedElement).where(
                SharedElement.id.in_(ids),
                SharedElement.is_deleted == False,  # noqa: E712
            )
        )
        by_id = {e.id: e for e in res.scalars().all()}
        dirty = False
        for it in body.items:
            kind = "texture" if it.element_kind == "texture" else "control"
            overrides[it.element_id] = kind
            el = by_id.get(it.element_id)
            if el is not None and el.element_kind is None:
                el.element_kind = kind
                el.updated_at = utcnow()
                finalized_ids.append(el.id)
                dirty = True
        if dirty:
            await db.commit()

    # Persist per-project kind overrides alongside project-private deconstruct crops
    crops_dir = get_nas_deconstruct_asset_path(user.ldap_username, project_id, "crops", "0" * 64).parent
    override_path = crops_dir.parent / "kind_overrides.json"
    atomic_write_text(override_path, json.dumps(overrides, ensure_ascii=False))
    return {"ok": True, "finalized_ids": finalized_ids}


@router.post("/api/projects/{project_id}/deconstruct/image", response_model=DeconstructImageOut)
async def upload_deconstruct_image(
    project_id: str,
    file: UploadFile = File(...),
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_owned_project(db, project_id, user)
    raw = await design_library_routes.read_design_upload(file)
    try:
        png_bytes, img = await asyncio.to_thread(normalize_design_png, raw, deconstruct=True)
        width, height = img.size
        raw_hash = hashlib.sha256(raw).hexdigest()
        source_hash = hashlib.sha256(png_bytes).hexdigest()
        target = get_nas_deconstruct_asset_path(user.ldap_username, project_id, "sources", source_hash)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    if not target.exists():
        atomic_write_bytes(target, png_bytes)

    # Idempotently sync uploaded design source into project_designs pool (deduped by image_hash)
    existing_des = await db.execute(
        select(ProjectDesign).where(
            ProjectDesign.project_id == project_id,
            ProjectDesign.image_hash == source_hash,
        )
    )
    if existing_des.scalar_one_or_none() is None:
        max_order_res = await db.execute(
            select(func.coalesce(func.max(ProjectDesign.sort_order), -1)).where(
                ProjectDesign.project_id == project_id
            )
        )
        next_order = int(max_order_res.scalar_one() or 0) + 1
        raw_name = Path(file.filename or "设计稿").stem.strip()[:120] or "设计稿"
        db.add(
            ProjectDesign(
                project_id=project_id,
                name=raw_name,
                image_hash=source_hash,
                width=width,
                height=height,
                sort_order=next_order,
            )
        )
        await db.commit()

    return DeconstructImageOut(
        raw_hash=raw_hash,
        source_hash=source_hash,
        width=width,
        height=height,
        image_url=f"/api/projects/{project_id}/deconstruct/assets/sources/{source_hash}.png",
        size_bytes=len(png_bytes),
    )


@router.get("/api/projects/{project_id}/deconstruct/assets/{kind}/{image_hash}.png")
async def get_deconstruct_asset(
    project_id: str,
    kind: Literal["sources", "crops"],
    image_hash: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_owned_project(db, project_id, user)
    try:
        path = get_nas_deconstruct_asset_path(user.ldap_username, project_id, kind, image_hash)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="非法的拆解图片标识")
    if not path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="拆解图片不存在")
    return FileResponse(
        path,
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=31536000, immutable"},
    )


@router.post("/api/projects/{project_id}/deconstruct/extract", response_model=DeconstructExtractOut)
async def extract_deconstruct_components(
    project_id: str,
    body: DeconstructExtractRequest,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_owned_project(db, project_id, user)
    try:
        source_path = resolve_reference_design_path(user.ldap_username, project_id, body.source_hash)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if not source_path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="设计稿原图不存在，请重新上传")

    logger.info(
        "deconstruct extract request user=%s project=%s source=%s",
        user.ldap_username, project_id, body.source_hash[:12],
    )

    # Resolve user BYOK key
    user_setting = await db.get(UserSetting, user.ldap_username)
    if user_setting:
        try:
            resolved_key = decrypt_api_key(user_setting.api_key_encrypted)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"API_KEY_REQUIRED: {exc}")
    elif settings.require_byok:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="API_KEY_REQUIRED: 请先在右上角配置您的个人 API Key 后再调用图元拆解",
        )
    else:
        resolved_key = settings.llm_api_key

    png_bytes = source_path.read_bytes()
    from PIL import Image as _PilImage
    with _PilImage.open(source_path) as im:
        width, height = im.size

    # F2.5: Query compact active shared elements catalog (<= 60) for single-call auto-match
    cat_res = await db.execute(
        select(SharedElement)
        .where(SharedElement.is_deleted == False)  # noqa: E712
        .order_by(SharedElement.is_preset.desc(), SharedElement.updated_at.desc())
        .limit(240)
    )
    catalog_elements = [
        {
            "id": el.id,
            "name": el.name,
            "category": el.category,
            "image_hash": el.image_hash,
            "element_kind": getattr(el, "element_kind", None),
            "appearance_desc": el.appearance_desc or el.purpose or el.description or "",
        }
        for el in cat_res.scalars().all()
    ]

    harness = parse_harness(user_setting.harness_json if user_setting else None)
    model_id, extract_key, extract_gateway = resolve_deconstruct(user_setting, harness, resolved_key)
    try:
        raw_items, latency_ms, repaired, warnings = await extract_components_via_vision(
            png_bytes=png_bytes,
            width=width,
            height=height,
            api_key=extract_key,
            gateway_base_url=extract_gateway,
            model_id=model_id,
            catalog_elements=catalog_elements,
            extra_prompt=harness.dc_extra_prompt,
        )
    except ValueError as exc:
        logger.warning("deconstruct extract rejected project=%s model=%s: %s", project_id, model_id, exc)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    items = [DeconstructItemOut(**row) for row in raw_items]
    matched_count = sum(1 for row in raw_items if row.get("matched_element_id"))
    logger.info(
        "deconstruct extract ok project=%s items=%d matched=%d repaired=%s latency_ms=%d warnings=%d",
        project_id, len(items), matched_count, repaired, latency_ms, len(warnings),
    )
    return DeconstructExtractOut(
        source_hash=body.source_hash,
        width=width,
        height=height,
        items=items,
        model=model_id,
        latency_ms=latency_ms,
        repaired=repaired,
        warnings=warnings,
    )


@router.post("/api/projects/{project_id}/deconstruct/crop", response_model=DeconstructCropOut)
async def crop_deconstruct_regions(
    project_id: str,
    body: DeconstructCropRequest,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_owned_project(db, project_id, user)
    try:
        source_path = resolve_reference_design_path(user.ldap_username, project_id, body.source_hash)
        crops_raw = crop_design_regions(source_path, body.items, user.ldap_username, project_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    return DeconstructCropOut(
        source_hash=body.source_hash,
        crops=[CroppedAssetOut(**c) for c in crops_raw],
    )


@router.post("/api/projects/{project_id}/deconstruct/promote", response_model=ElementOut, status_code=status.HTTP_201_CREATED)
async def promote_deconstruct_crop_to_shared(
    project_id: str,
    body: DeconstructPromoteRequest,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_owned_project(db, project_id, user)
    try:
        crop_path = get_nas_deconstruct_asset_path(user.ldap_username, project_id, "crops", body.crop_hash)
        shared_path = get_nas_element_image_path(body.crop_hash)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    if not crop_path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="私有裁片文件不存在，请先执行裁切")

    if not shared_path.exists():
        atomic_write_bytes(shared_path, crop_path.read_bytes())

    app_txt = (body.appearance_desc or "").strip()
    eff_txt = (body.effect_desc or "").strip()
    int_txt = (body.interaction_desc or "").strip()
    purpose_txt = (body.purpose or "").strip() or app_txt or body.name.strip()
    behavior_parts = [p for p in [eff_txt, int_txt] if p]
    behavior_txt = (body.behavior or "").strip() or "；".join(behavior_parts)
    desc_txt = (body.description or "").strip() or (
        f"{purpose_txt}；{behavior_txt}".strip("；") if (purpose_txt or behavior_txt) else body.name.strip()
    )

    el = SharedElement(
        name=body.name.strip(),
        category=body.category.strip() or "通用控件",
        purpose=purpose_txt,
        behavior=behavior_txt,
        appearance_desc=app_txt or None,
        effect_desc=eff_txt or None,
        interaction_desc=int_txt or None,
        base_width=body.base_width,
        base_height=body.base_height,
        element_kind=body.element_kind,
        description=desc_txt,
        image_hash=body.crop_hash,
        nas_image_path=str(shared_path),
        creator_ldap=user.ldap_username,
        version=1,
        is_deleted=False,
        is_preset=False,
    )
    db.add(el)
    await db.commit()
    await db.refresh(el)
    return _serialize_element(el, user.ldap_username)
