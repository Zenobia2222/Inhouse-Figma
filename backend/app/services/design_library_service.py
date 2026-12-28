"""Store and resolve versioned design assets for the design library."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from fastapi import HTTPException, UploadFile
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    DesignAsset,
    DesignAssetVersion,
    DesignLibraryFolder,
    DesignLibraryProject,
)
from app.schemas import (
    DesignAssetOut,
    DesignAssetVersionOut,
)
from app.storage import (
    MAX_DESIGN_UPLOAD_BYTES,
    atomic_write_bytes,
    get_nas_deconstruct_asset_path,
    normalize_design_png,
)


async def read_design_upload(file: UploadFile) -> bytes:
    data = bytearray()
    while chunk := await file.read(min(1024 * 1024, MAX_DESIGN_UPLOAD_BYTES + 1 - len(data))):
        if len(data) + len(chunk) > MAX_DESIGN_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="设计稿图片不能超过 20MB")
        data.extend(chunk)
    return bytes(data)


async def active_project(db: AsyncSession, project_id: str) -> DesignLibraryProject:
    project = await db.scalar(select(DesignLibraryProject).where(
        DesignLibraryProject.id == project_id, DesignLibraryProject.is_deleted.is_(False)
    ))
    if not project:
        raise HTTPException(status_code=404, detail="设计稿库项目不存在")
    return project


def active_assets():
    return select(DesignAsset).join(
        DesignLibraryProject, DesignLibraryProject.id == DesignAsset.library_project_id
    ).where(DesignAsset.is_deleted.is_(False), DesignLibraryProject.is_deleted.is_(False))


async def active_asset(db: AsyncSession, asset_id: str, *, lock: bool = False) -> DesignAsset:
    stmt = active_assets().where(DesignAsset.id == asset_id).execution_options(populate_existing=True)
    asset = await db.scalar(stmt.with_for_update() if lock else stmt)
    if not asset:
        raise HTTPException(status_code=404, detail="设计稿不存在")
    return asset


async def get_library_version(db: AsyncSession, version_id: str, *, historical: bool = False):
    stmt = select(DesignAssetVersion, DesignAsset).join(
        DesignAsset, DesignAsset.id == DesignAssetVersion.asset_id
    ).where(DesignAssetVersion.id == version_id)
    if not historical:
        stmt = stmt.where(
            DesignAssetVersion.is_deleted.is_(False),
            DesignAsset.id.in_(active_assets().with_only_columns(DesignAsset.id)),
        )
    return (await db.execute(stmt)).one_or_none()


def as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _design_image_url(image_hash: str) -> str:
    return f"/api/design-library/assets/{image_hash}.png"


def _design_thumb_url(image_hash: str) -> str:
    return f"/api/design-library/assets/{image_hash}.png?variant=thumb"


def serialize_version(
    v: DesignAssetVersion,
    *,
    latest_version_num: int,
    user_ldap: str,
    asset_creator_ldap: str,
) -> DesignAssetVersionOut:
    return DesignAssetVersionOut(
        id=v.id,
        asset_id=v.asset_id,
        version_num=v.version_num,
        version_label=v.version_label or "",
        note=v.note or "",
        image_hash=v.image_hash,
        image_url=_design_image_url(v.image_hash),
        thumb_url=_design_thumb_url(v.image_hash),
        width=v.width,
        height=v.height,
        file_size=v.file_size,
        uploader_ldap=v.uploader_ldap,
        mastergo_url=v.mastergo_url,
        is_latest=(v.version_num == latest_version_num and not v.is_deleted),
        can_delete=(user_ldap == v.uploader_ldap or user_ldap == asset_creator_ldap),
        created_at=as_utc(v.created_at) or v.created_at,
    )


def save_temp_reference_sync(user_ldap: str, project_id: str, raw_bytes: bytes) -> tuple[str, int, int, int]:
    """Normalize and store a temp project-private reference image in deconstruct/sources/."""
    import hashlib

    png_bytes, img = normalize_design_png(raw_bytes)
    width, height = img.size
    sha = hashlib.sha256(png_bytes).hexdigest()
    target = get_nas_deconstruct_asset_path(user_ldap, project_id, "sources", sha)
    if not target.exists():
        atomic_write_bytes(target, png_bytes)
    return sha, width, height, len(png_bytes)


async def find_active_duplicate(db: AsyncSession, image_hash: str) -> Optional[dict]:
    """Return existing active design asset info when SHA-256 already exists in non-deleted versions."""
    # Serialize same-image inserts across PostgreSQL workers, even for different assets.
    if db.get_bind().dialect.name == "postgresql":
        await db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(image_hash, 0))))
    stmt = (
        select(DesignAssetVersion, DesignAsset, DesignLibraryProject, DesignLibraryFolder)
        .join(DesignAsset, DesignAsset.id == DesignAssetVersion.asset_id)
        .join(DesignLibraryProject, DesignLibraryProject.id == DesignAsset.library_project_id)
        .outerjoin(DesignLibraryFolder, DesignLibraryFolder.id == DesignAsset.folder_id)
        .where(
            DesignAssetVersion.image_hash == image_hash,
            DesignAssetVersion.is_deleted == False,  # noqa: E712
            DesignAsset.is_deleted == False,  # noqa: E712
            DesignLibraryProject.is_deleted == False,  # noqa: E712
        )
        .order_by(DesignAssetVersion.created_at.desc())
        .limit(1)
    )
    row = (await db.execute(stmt)).first()
    if not row:
        return None
    ver, asset, proj, folder = row
    folder_name = folder.name if folder and not folder.is_deleted else "未分类"
    return {
        "code": "DESIGN_DUPLICATE",
        "message": f"与已有稿件「{proj.name} / {folder_name} / {asset.name} v{ver.version_num}」完全相同",
        "existing_asset_id": asset.id,
        "existing_asset_name": asset.name,
        "existing_project_id": proj.id,
        "existing_project_name": proj.name,
        "existing_folder_name": folder_name,
        "existing_version_id": ver.id,
        "existing_version_num": ver.version_num,
    }


async def load_asset_summaries(
    db: AsyncSession,
    assets: list[DesignAsset],
    user_ldap: str,
) -> list[DesignAssetOut]:
    if not assets:
        return []
    asset_ids = [a.id for a in assets]
    proj_ids = list({a.library_project_id for a in assets})
    folder_ids = list({a.folder_id for a in assets if a.folder_id})

    proj_map = {
        p.id: p.name
        for p in (
            await db.execute(select(DesignLibraryProject).where(DesignLibraryProject.id.in_(proj_ids)))
        ).scalars()
    }
    folder_map = {}
    if folder_ids:
        folder_map = {
            f.id: f.name
            for f in (
                await db.execute(
                    select(DesignLibraryFolder).where(
                        DesignLibraryFolder.id.in_(folder_ids),
                        DesignLibraryFolder.is_deleted == False,  # noqa: E712
                    )
                )
            ).scalars()
        }

    # Single batch aggregation for latest_version_num & version_count (no cached columns!)
    agg_rows = (
        await db.execute(
            select(
                DesignAssetVersion.asset_id,
                func.max(DesignAssetVersion.version_num),
                func.count(DesignAssetVersion.id),
            )
            .where(
                DesignAssetVersion.asset_id.in_(asset_ids),
                DesignAssetVersion.is_deleted == False,  # noqa: E712
            )
            .group_by(DesignAssetVersion.asset_id)
        )
    ).all()
    latest_num_map: dict[str, int] = {aid: int(mx or 0) for aid, mx, _cnt in agg_rows}
    count_map: dict[str, int] = {aid: int(cnt or 0) for aid, _mx, cnt in agg_rows}

    latest_ver_map: dict[str, DesignAssetVersion] = {}
    if latest_num_map:
        vers = (
            await db.execute(
                select(DesignAssetVersion).where(
                    DesignAssetVersion.asset_id.in_(list(latest_num_map.keys())),
                    DesignAssetVersion.is_deleted == False,  # noqa: E712
                )
            )
        ).scalars()
        for v in vers:
            if v.version_num == latest_num_map.get(v.asset_id):
                latest_ver_map[v.asset_id] = v

    results: list[DesignAssetOut] = []
    for a in assets:
        lnum = latest_num_map.get(a.id, 0)
        lv = latest_ver_map.get(a.id)
        results.append(
            DesignAssetOut(
                id=a.id,
                library_project_id=a.library_project_id,
                library_project_name=proj_map.get(a.library_project_id, ""),
                folder_id=a.folder_id if a.folder_id in folder_map else None,
                folder_name=folder_map.get(a.folder_id, "未分类") if a.folder_id else "未分类",
                name=a.name,
                creator_ldap=a.creator_ldap,
                can_delete=(a.creator_ldap == user_ldap),
                version_count=count_map.get(a.id, 0),
                latest_version_num=lnum,
                latest_version=serialize_version(
                    lv,
                    latest_version_num=lnum,
                    user_ldap=user_ldap,
                    asset_creator_ldap=a.creator_ldap,
                )
                if lv
                else None,
                created_at=as_utc(a.created_at) or a.created_at,
                updated_at=as_utc(a.updated_at) or a.updated_at,
            )
        )
    return results


# ---------------------------------------------------------------------------
# Projects
# ---------------------------------------------------------------------------
