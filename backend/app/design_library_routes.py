from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import UserInfo, get_current_user
from app.database import get_db
from app.models import (
    DesignAsset,
    DesignAssetVersion,
    DesignLibraryFolder,
    DesignLibraryProject,
    Project,
    utcnow,
)
from app.schemas import (
    DesignAssetDetailOut,
    DesignAssetOut,
    DesignAssetUpdate,
    DesignAssetVersionOut,
    DesignLibraryFolderCreate,
    DesignLibraryFolderOut,
    DesignLibraryFolderUpdate,
    DesignLibraryProjectCreate,
    DesignLibraryProjectOut,
    DesignLibraryProjectUpdate,
    ReferenceUploadOut,
)
from app.services.design_library_service import (
    active_asset,
    active_assets,
    active_project,
    as_utc,
    find_active_duplicate,
    get_library_version as get_library_version,
    load_asset_summaries,
    read_design_upload,
    save_temp_reference_sync,
    serialize_version,
)
from app.storage import (
    _SAFE_HASH_RE,
    get_nas_design_image_variant_path,
    save_immutable_design_image,
)

router = APIRouter(tags=["design-library"])

_VERSION_LOCK = asyncio.Lock()
_ALLOWED_VERSION_LABELS = {"", "评审中", "已定稿", "临时草稿"}


@router.get("/api/design-library/projects", response_model=list[DesignLibraryProjectOut])
async def list_library_projects(
    _user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    projects = list(
        (
            await db.execute(
                select(DesignLibraryProject)
                .where(DesignLibraryProject.is_deleted == False)  # noqa: E712
                .order_by(DesignLibraryProject.sort_order, DesignLibraryProject.created_at.desc())
            )
        ).scalars()
    )
    if not projects:
        return []
    pids = [p.id for p in projects]
    f_counts = dict(
        (
            await db.execute(
                select(DesignLibraryFolder.library_project_id, func.count(DesignLibraryFolder.id))
                .where(
                    DesignLibraryFolder.library_project_id.in_(pids),
                    DesignLibraryFolder.is_deleted == False,  # noqa: E712
                )
                .group_by(DesignLibraryFolder.library_project_id)
            )
        ).all()
    )
    a_counts = dict(
        (
            await db.execute(
                select(DesignAsset.library_project_id, func.count(DesignAsset.id))
                .where(
                    DesignAsset.library_project_id.in_(pids),
                    DesignAsset.is_deleted == False,  # noqa: E712
                )
                .group_by(DesignAsset.library_project_id)
            )
        ).all()
    )
    return [
        DesignLibraryProjectOut(
            id=p.id,
            name=p.name,
            description=p.description or "",
            creator_ldap=p.creator_ldap,
            can_delete=(p.creator_ldap == _user.ldap_username),
            sort_order=p.sort_order,
            folder_count=int(f_counts.get(p.id, 0)),
            asset_count=int(a_counts.get(p.id, 0)),
            created_at=as_utc(p.created_at) or p.created_at,
            updated_at=as_utc(p.updated_at) or p.updated_at,
        )
        for p in projects
    ]


@router.post("/api/design-library/projects", response_model=DesignLibraryProjectOut, status_code=status.HTTP_201_CREATED)
async def create_library_project(
    body: DesignLibraryProjectCreate,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="项目名称不能为空")
    dup = await db.scalar(
        select(DesignLibraryProject.id).where(
            DesignLibraryProject.name == name,
            DesignLibraryProject.is_deleted == False,  # noqa: E712
        )
    )
    if dup:
        raise HTTPException(status_code=409, detail=f"设计稿库中已存在同名项目「{name}」")
    proj = DesignLibraryProject(
        name=name,
        description=body.description.strip(),
        creator_ldap=user.ldap_username,
        sort_order=body.sort_order,
    )
    db.add(proj)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409, detail=f"设计稿库中已存在同名项目「{name}」")
    await db.refresh(proj)
    return DesignLibraryProjectOut(
        id=proj.id,
        name=proj.name,
        description=proj.description or "",
        creator_ldap=proj.creator_ldap,
        can_delete=True,
        sort_order=proj.sort_order,
        folder_count=0,
        asset_count=0,
        created_at=as_utc(proj.created_at) or proj.created_at,
        updated_at=as_utc(proj.updated_at) or proj.updated_at,
    )


@router.patch("/api/design-library/projects/{project_id}", response_model=DesignLibraryProjectOut)
async def update_library_project(
    project_id: str,
    body: DesignLibraryProjectUpdate,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj = await active_project(db, project_id)
    if body.name is not None:
        name = body.name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="项目名称不能为空")
        if name != proj.name:
            dup = await db.scalar(
                select(DesignLibraryProject.id).where(
                    DesignLibraryProject.name == name,
                    DesignLibraryProject.is_deleted == False,  # noqa: E712
                    DesignLibraryProject.id != proj.id,
                )
            )
            if dup:
                raise HTTPException(status_code=409, detail=f"已存在同名项目「{name}」")
            proj.name = name
    if body.description is not None:
        proj.description = body.description.strip()
    if body.sort_order is not None:
        proj.sort_order = body.sort_order
    proj.updated_at = utcnow()
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409, detail="项目名称已存在")
    await db.refresh(proj)
    f_cnt = await db.scalar(
        select(func.count(DesignLibraryFolder.id)).where(
            DesignLibraryFolder.library_project_id == proj.id,
            DesignLibraryFolder.is_deleted == False,  # noqa: E712
        )
    )
    a_cnt = await db.scalar(
        select(func.count(DesignAsset.id)).where(
            DesignAsset.library_project_id == proj.id,
            DesignAsset.is_deleted == False,  # noqa: E712
        )
    )
    return DesignLibraryProjectOut(
        id=proj.id,
        name=proj.name,
        description=proj.description or "",
        creator_ldap=proj.creator_ldap,
        can_delete=(proj.creator_ldap == user.ldap_username),
        sort_order=proj.sort_order,
        folder_count=int(f_cnt or 0),
        asset_count=int(a_cnt or 0),
        created_at=as_utc(proj.created_at) or proj.created_at,
        updated_at=as_utc(proj.updated_at) or proj.updated_at,
    )


@router.delete("/api/design-library/projects/{project_id}")
async def delete_library_project(
    project_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj = await active_project(db, project_id)
    if proj.creator_ldap != user.ldap_username:
        raise HTTPException(status_code=403, detail="仅项目创建人可删除该项目")
    proj.is_deleted = True
    proj.updated_at = utcnow()
    await db.commit()
    return {"ok": True}


# ---------------------------------------------------------------------------
# Folders
# ---------------------------------------------------------------------------
@router.get("/api/design-library/projects/{project_id}/folders", response_model=list[DesignLibraryFolderOut])
async def list_library_folders(
    project_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await active_project(db, project_id)
    folders = list(
        (
            await db.execute(
                select(DesignLibraryFolder)
                .where(
                    DesignLibraryFolder.library_project_id == project_id,
                    DesignLibraryFolder.is_deleted == False,  # noqa: E712
                )
                .order_by(DesignLibraryFolder.sort_order, DesignLibraryFolder.created_at.asc())
            )
        ).scalars()
    )
    if not folders:
        return []
    fids = [f.id for f in folders]
    counts = dict(
        (
            await db.execute(
                select(DesignAsset.folder_id, func.count(DesignAsset.id))
                .where(
                    DesignAsset.folder_id.in_(fids),
                    DesignAsset.is_deleted == False,  # noqa: E712
                )
                .group_by(DesignAsset.folder_id)
            )
        ).all()
    )
    return [
        DesignLibraryFolderOut(
            id=f.id,
            library_project_id=f.library_project_id,
            name=f.name,
            creator_ldap=f.creator_ldap,
            can_delete=(f.creator_ldap == user.ldap_username),
            sort_order=f.sort_order,
            asset_count=int(counts.get(f.id, 0)),
            created_at=as_utc(f.created_at) or f.created_at,
            updated_at=as_utc(f.updated_at) or f.updated_at,
        )
        for f in folders
    ]


@router.post("/api/design-library/projects/{project_id}/folders", response_model=DesignLibraryFolderOut, status_code=status.HTTP_201_CREATED)
async def create_library_folder(
    project_id: str,
    body: DesignLibraryFolderCreate,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await active_project(db, project_id)
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="文件夹名称不能为空")
    dup = await db.scalar(
        select(DesignLibraryFolder.id).where(
            DesignLibraryFolder.library_project_id == project_id,
            DesignLibraryFolder.name == name,
            DesignLibraryFolder.is_deleted == False,  # noqa: E712
        )
    )
    if dup:
        raise HTTPException(status_code=409, detail=f"该项目下已存在同名文件夹「{name}」")
    folder = DesignLibraryFolder(
        library_project_id=project_id,
        name=name,
        creator_ldap=user.ldap_username,
        sort_order=body.sort_order,
    )
    db.add(folder)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409, detail=f"该项目下已存在同名文件夹「{name}」")
    await db.refresh(folder)
    return DesignLibraryFolderOut(
        id=folder.id,
        library_project_id=folder.library_project_id,
        name=folder.name,
        creator_ldap=folder.creator_ldap,
        can_delete=True,
        sort_order=folder.sort_order,
        asset_count=0,
        created_at=as_utc(folder.created_at) or folder.created_at,
        updated_at=as_utc(folder.updated_at) or folder.updated_at,
    )


@router.patch("/api/design-library/folders/{folder_id}", response_model=DesignLibraryFolderOut)
async def update_library_folder(
    folder_id: str,
    body: DesignLibraryFolderUpdate,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    folder = await db.get(DesignLibraryFolder, folder_id)
    if not folder or folder.is_deleted:
        raise HTTPException(status_code=404, detail="文件夹不存在")
    if body.name is not None:
        name = body.name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="文件夹名称不能为空")
        if name != folder.name:
            dup = await db.scalar(
                select(DesignLibraryFolder.id).where(
                    DesignLibraryFolder.library_project_id == folder.library_project_id,
                    DesignLibraryFolder.name == name,
                    DesignLibraryFolder.is_deleted == False,  # noqa: E712
                    DesignLibraryFolder.id != folder.id,
                )
            )
            if dup:
                raise HTTPException(status_code=409, detail=f"该项目下已存在同名文件夹「{name}」")
            folder.name = name
    if body.sort_order is not None:
        folder.sort_order = body.sort_order
    folder.updated_at = utcnow()
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409, detail="文件夹名称已存在")
    await db.refresh(folder)
    cnt = await db.scalar(
        select(func.count(DesignAsset.id)).where(
            DesignAsset.folder_id == folder.id,
            DesignAsset.is_deleted == False,  # noqa: E712
        )
    )
    return DesignLibraryFolderOut(
        id=folder.id,
        library_project_id=folder.library_project_id,
        name=folder.name,
        creator_ldap=folder.creator_ldap,
        can_delete=(folder.creator_ldap == user.ldap_username),
        sort_order=folder.sort_order,
        asset_count=int(cnt or 0),
        created_at=as_utc(folder.created_at) or folder.created_at,
        updated_at=as_utc(folder.updated_at) or folder.updated_at,
    )


@router.delete("/api/design-library/folders/{folder_id}")
async def delete_library_folder(
    folder_id: str,
    move_assets_to_uncategorized: bool = Query(default=False),
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    folder = await db.get(DesignLibraryFolder, folder_id)
    if not folder or folder.is_deleted:
        raise HTTPException(status_code=404, detail="文件夹不存在")
    if folder.creator_ldap != user.ldap_username:
        raise HTTPException(status_code=403, detail="仅文件夹创建人可删除该文件夹")
    child_count = int(
        (
            await db.scalar(
                select(func.count(DesignAsset.id)).where(
                    DesignAsset.folder_id == folder.id,
                    DesignAsset.is_deleted == False,  # noqa: E712
                )
            )
        )
        or 0
    )
    if child_count > 0 and not move_assets_to_uncategorized:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "FOLDER_NOT_EMPTY",
                "message": f"该文件夹内有 {child_count} 份设计稿，请确认是否将其移入「未分类」后再删除。",
                "asset_count": child_count,
            },
        )
    if child_count > 0:
        await db.execute(
            update(DesignAsset)
            .where(DesignAsset.folder_id == folder.id, DesignAsset.is_deleted == False)  # noqa: E712
            .values(folder_id=None, updated_at=utcnow())
        )
    folder.is_deleted = True
    folder.updated_at = utcnow()
    await db.commit()
    return {"ok": True, "moved_to_uncategorized": child_count}


# ---------------------------------------------------------------------------
# Immutable Content-Addressed Image Serving (MUST precede /assets/{asset_id})
# ---------------------------------------------------------------------------
@router.get("/api/design-library/assets/{image_hash}.png")
async def serve_design_library_image(
    image_hash: str,
    request: Request,
    variant: str = Query(default="original"),
    _user: UserInfo = Depends(get_current_user),
):
    h = image_hash.strip().lower()
    if not _SAFE_HASH_RE.match(h):
        raise HTTPException(status_code=400, detail="非法的共享设计稿图片标识")
    eff_variant = "thumb" if variant == "thumb" else "original"
    etag = f'"{h}-{eff_variant}"'
    if request.headers.get("if-none-match") == etag:
        return Response(
            status_code=304,
            headers={"ETag": etag, "Cache-Control": "private, max-age=31536000, immutable"},
        )
    try:
        path = get_nas_design_image_variant_path(h, variant=eff_variant)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not path.exists():
        raise HTTPException(status_code=404, detail="设计稿图片不存在")
    return FileResponse(
        path,
        media_type="image/png",
        headers={"ETag": etag, "Cache-Control": "private, max-age=31536000, immutable"},
    )


# ---------------------------------------------------------------------------
# Assets & Immutable Versions
# ---------------------------------------------------------------------------
@router.get("/api/design-library/assets", response_model=list[DesignAssetOut])
async def list_library_assets(
    project_id: Optional[str] = Query(default=None),
    folder_id: Optional[str] = Query(default=None),
    uncategorized: bool = Query(default=False),
    q: Optional[str] = Query(default=None),
    scope: str = Query(default="all"),
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = active_assets()
    if project_id:
        stmt = stmt.where(DesignAsset.library_project_id == project_id)
    if uncategorized:
        stmt = stmt.where(DesignAsset.folder_id.is_(None))
    elif folder_id:
        stmt = stmt.where(DesignAsset.folder_id == folder_id)

    if scope == "mine":
        mine_sub = select(DesignAssetVersion.asset_id).where(
            DesignAssetVersion.uploader_ldap == user.ldap_username,
            DesignAssetVersion.is_deleted == False,  # noqa: E712
        )
        stmt = stmt.where(or_(DesignAsset.creator_ldap == user.ldap_username, DesignAsset.id.in_(mine_sub)))
    elif scope == "week":
        cutoff = utcnow() - timedelta(days=7)
        stmt = stmt.where(DesignAsset.updated_at >= cutoff)

    kw = (q or "").strip()
    if kw:
        like = f"%{kw}%"
        ver_match_sub = select(DesignAssetVersion.asset_id).where(
            DesignAssetVersion.is_deleted == False,  # noqa: E712
            or_(
                DesignAssetVersion.version_label.ilike(like),
                DesignAssetVersion.note.ilike(like),
                DesignAssetVersion.uploader_ldap.ilike(like),
            ),
        )
        stmt = stmt.where(
            or_(
                DesignAsset.name.ilike(like),
                DesignAsset.creator_ldap.ilike(like),
                DesignAsset.id.in_(ver_match_sub),
            )
        )

    stmt = stmt.order_by(DesignAsset.updated_at.desc()).limit(200)
    assets = list((await db.execute(stmt)).scalars())
    return await load_asset_summaries(db, assets, user.ldap_username)


@router.post("/api/design-library/assets", response_model=DesignAssetDetailOut, status_code=status.HTTP_201_CREATED)
async def create_library_asset(
    library_project_id: str = Form(...),
    name: str = Form(...),
    folder_id: Optional[str] = Form(default=None),
    version_label: str = Form(default=""),
    note: str = Form(default=""),
    mastergo_url: Optional[str] = Form(default=None),
    force: bool = Form(default=False),
    file: UploadFile = File(...),
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await active_project(db, library_project_id)
    clean_folder_id = (folder_id or "").strip() or None
    if clean_folder_id:
        fld = await db.get(DesignLibraryFolder, clean_folder_id)
        if not fld or fld.is_deleted or fld.library_project_id != library_project_id:
            raise HTTPException(status_code=404, detail="目标文件夹不存在或不属于该项目")
    clean_name = name.strip()
    if not clean_name or len(clean_name) > 120:
        raise HTTPException(status_code=400, detail="设计稿名称长度需在 1~120 字符之间")
    clean_label = version_label.strip()
    if clean_label not in _ALLOWED_VERSION_LABELS:
        raise HTTPException(status_code=400, detail="状态标签仅支持：评审中 / 已定稿 / 临时草稿 / 留空")
    clean_note = note.strip()[:80]
    clean_mg_url = (mastergo_url or "").strip()[:1024] or None

    raw = await read_design_upload(file)

    # Decode and persist before entering the version lock.
    try:
        sha, _path, width, height, file_size = await asyncio.to_thread(save_immutable_design_image, raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    async with _VERSION_LOCK:
        await active_project(db, library_project_id)
        if not force:
            dup = await find_active_duplicate(db, sha)
            if dup:
                raise HTTPException(status_code=409, detail=dup)

        now = utcnow()
        asset = DesignAsset(
            library_project_id=library_project_id,
            folder_id=clean_folder_id,
            name=clean_name,
            creator_ldap=user.ldap_username,
            created_at=now,
            updated_at=now,
        )
        db.add(asset)
        await db.flush()
        ver = DesignAssetVersion(
            asset_id=asset.id,
            version_num=1,
            version_label=clean_label,
            note=clean_note,
            image_hash=sha,
            width=width,
            height=height,
            file_size=file_size,
            uploader_ldap=user.ldap_username,
            mastergo_url=clean_mg_url,
            created_at=now,
        )
        db.add(ver)
        await db.commit()
    await db.refresh(asset)
    await db.refresh(ver)
    summary = (await load_asset_summaries(db, [asset], user.ldap_username))[0]
    ver_out = serialize_version(ver, latest_version_num=1, user_ldap=user.ldap_username, asset_creator_ldap=asset.creator_ldap)
    return DesignAssetDetailOut(**summary.model_dump(), versions=[ver_out])


@router.get("/api/design-library/assets/{asset_id}", response_model=DesignAssetDetailOut)
async def get_library_asset_detail(
    asset_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    asset = await active_asset(db, asset_id)
    summary = (await load_asset_summaries(db, [asset], user.ldap_username))[0]
    vers = list(
        (
            await db.execute(
                select(DesignAssetVersion)
                .where(
                    DesignAssetVersion.asset_id == asset.id,
                    DesignAssetVersion.is_deleted == False,  # noqa: E712
                )
                .order_by(DesignAssetVersion.version_num.desc())
            )
        ).scalars()
    )
    ver_outs = [
        serialize_version(
            v,
            latest_version_num=summary.latest_version_num,
            user_ldap=user.ldap_username,
            asset_creator_ldap=asset.creator_ldap,
        )
        for v in vers
    ]
    return DesignAssetDetailOut(**summary.model_dump(), versions=ver_outs)


@router.patch("/api/design-library/assets/{asset_id}", response_model=DesignAssetOut)
async def update_library_asset(
    asset_id: str,
    body: DesignAssetUpdate,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    asset = await active_asset(db, asset_id)
    if "name" in body.model_fields_set and body.name is not None:
        clean_name = body.name.strip()
        if not clean_name:
            raise HTTPException(status_code=400, detail="设计稿名称不能为空")
        asset.name = clean_name
    if "folder_id" in body.model_fields_set:
        clean_fid = (body.folder_id or "").strip() or None
        if clean_fid is not None:
            fld = await db.get(DesignLibraryFolder, clean_fid)
            if not fld or fld.is_deleted or fld.library_project_id != asset.library_project_id:
                raise HTTPException(status_code=404, detail="目标文件夹不存在或不属于该项目")
        asset.folder_id = clean_fid
    asset.updated_at = utcnow()
    await db.commit()
    await db.refresh(asset)
    return (await load_asset_summaries(db, [asset], user.ldap_username))[0]


@router.delete("/api/design-library/assets/{asset_id}")
async def delete_library_asset(
    asset_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    asset = await active_asset(db, asset_id)
    if asset.creator_ldap != user.ldap_username:
        raise HTTPException(status_code=403, detail="仅设计稿创建人可删除该条目")
    asset.is_deleted = True
    asset.updated_at = utcnow()
    await db.commit()
    return {"ok": True}


@router.post(
    "/api/design-library/assets/{asset_id}/versions",
    response_model=DesignAssetVersionOut,
    status_code=status.HTTP_201_CREATED,
)
async def append_library_asset_version(
    asset_id: str,
    version_label: str = Form(default=""),
    note: str = Form(default=""),
    mastergo_url: Optional[str] = Form(default=None),
    force: bool = Form(default=False),
    file: UploadFile = File(...),
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await active_asset(db, asset_id)
    clean_label = version_label.strip()
    if clean_label not in _ALLOWED_VERSION_LABELS:
        raise HTTPException(status_code=400, detail="状态标签仅支持：评审中 / 已定稿 / 临时草稿 / 留空")
    clean_note = note.strip()[:80]
    clean_mg_url = (mastergo_url or "").strip()[:1024] or None

    raw = await read_design_upload(file)

    try:
        sha, _path, width, height, file_size = await asyncio.to_thread(save_immutable_design_image, raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    async with _VERSION_LOCK:
        for _attempt in range(3):
            # A rollback expires all ORM objects. Reload parents and recheck duplicates on every attempt.
            asset = await active_asset(db, asset_id, lock=True)
            if not force:
                dup = await find_active_duplicate(db, sha)
                if dup:
                    raise HTTPException(status_code=409, detail=dup)
            max_ver = int(
                (
                    await db.scalar(
                        select(func.coalesce(func.max(DesignAssetVersion.version_num), 0)).where(
                            DesignAssetVersion.asset_id == asset_id
                        )
                    )
                )
                or 0
            )
            now = utcnow()
            ver = DesignAssetVersion(
                asset_id=asset_id,
                version_num=max_ver + 1,
                version_label=clean_label,
                note=clean_note,
                image_hash=sha,
                width=width,
                height=height,
                file_size=file_size,
                uploader_ldap=user.ldap_username,
                mastergo_url=clean_mg_url,
                created_at=now,
            )
            db.add(ver)
            asset.updated_at = now
            try:
                await db.commit()
                await db.refresh(ver)
                return serialize_version(
                    ver,
                    latest_version_num=ver.version_num,
                    user_ldap=user.ldap_username,
                    asset_creator_ldap=asset.creator_ldap,
                )
            except IntegrityError:
                await db.rollback()
    raise HTTPException(status_code=409, detail="版本并发冲突，请重试")


@router.delete("/api/design-library/versions/{version_id}")
async def delete_library_asset_version(
    version_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await get_library_version(db, version_id)
    if not row:
        raise HTTPException(status_code=404, detail="设计稿版本不存在")
    ver, asset = row
    creator = asset.creator_ldap
    if ver.uploader_ldap != user.ldap_username and creator != user.ldap_username:
        raise HTTPException(status_code=403, detail="仅该版本上传人或稿件创建人可删除此版本")
    ver.is_deleted = True
    asset.updated_at = utcnow()
    await db.commit()
    return {"ok": True}


# ---------------------------------------------------------------------------
# #17 Lightweight temp reference upload (project-private, does NOT enter shared library)
# ---------------------------------------------------------------------------
@router.post("/api/projects/{project_id}/references/upload", response_model=ReferenceUploadOut)
async def upload_temp_reference_image(
    project_id: str,
    file: UploadFile = File(...),
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj = await db.get(Project, project_id)
    if not proj or proj.owner_ldap != user.ldap_username:
        raise HTTPException(status_code=404, detail="项目不存在或无访问权限")
    raw = await read_design_upload(file)
    try:
        sha, width, height, file_size = await asyncio.to_thread(
            save_temp_reference_sync, user.ldap_username, project_id, raw
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    clean_name = (file.filename or f"reference_{sha[:8]}.png").strip()[:120]
    return ReferenceUploadOut(
        image_hash=sha,
        image_url=f"/api/projects/{project_id}/deconstruct/assets/sources/{sha}.png",
        width=width,
        height=height,
        file_size=file_size,
        name=clean_name,
    )
