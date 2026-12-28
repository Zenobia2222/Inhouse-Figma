"""Handle MasterGo snapshot imports and bundle requests."""

from __future__ import annotations

from typing import Optional

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    status,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.crypto import decrypt_api_key
from app.database import get_db
from app.mastergo_mcp import (
    MasterGoError,
    MasterGoMCPClient,
    MasterGoUrlError,
    parse_mastergo_url,
)
from app.mastergo_pipeline import (
    mastergo_import_manager,
    serialize_bundle_out,
)
from app.models import (
    MasterGoBundle,
    ProjectPage,
    UserSetting,
    utcnow,
)
from app.routers.deps import require_owned_page, require_owned_project
from app.routers.serializers import (
    as_utc,
)
from app.schemas import (
    MasterGoBundleOut,
    MasterGoImportRequest,
    MasterGoLayerItem,
    MasterGoPagesOut,
    MasterGoPagesRequest,
    UserInfo,
)

router = APIRouter()


async def _require_mastergo_token(db: AsyncSession, user: UserInfo) -> str:
    row = await db.get(UserSetting, user.ldap_username)
    if not row or not row.mastergo_token_encrypted:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="尚未配置 MasterGo 个人访问令牌，请先点击右上角「设置」保存您的 MasterGo Token。",
        )
    try:
        token = decrypt_api_key(row.mastergo_token_encrypted).strip()
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="MasterGo 令牌解密失败，请在设置中重新保存。",
        ) from exc
    if not token:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="MasterGo 个人访问令牌为空，请在设置中重新保存。",
        )
    return token


@router.post("/api/projects/{project_id}/mastergo/pages", response_model=MasterGoPagesOut)
async def list_mastergo_page_layers(
    project_id: str,
    body: MasterGoPagesRequest,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await require_owned_project(db, project_id, user)
    try:
        parsed = parse_mastergo_url(body.url)
    except MasterGoUrlError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=exc.message) from exc

    if parsed.resolved_layer_id:
        return MasterGoPagesOut(
            file_id=parsed.file_id,
            page_id=parsed.page_id,
            resolved_layer_id=parsed.resolved_layer_id,
            layers=[
                MasterGoLayerItem(
                    id=parsed.resolved_layer_id,
                    name=f"目标画板 ({parsed.resolved_layer_id})",
                    type="FRAME",
                )
            ],
        )

    token = await _require_mastergo_token(db, user)
    try:
        async with MasterGoMCPClient(token) as client:
            raw_layers = await client.list_page_layers(parsed.file_id, parsed.page_id or "")
    except MasterGoError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=exc.message) from exc

    return MasterGoPagesOut(
        file_id=parsed.file_id,
        page_id=parsed.page_id,
        resolved_layer_id=None,
        layers=[MasterGoLayerItem(**item) for item in raw_layers],
    )


@router.post(
    "/api/projects/{project_id}/mastergo/import",
    response_model=MasterGoBundleOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def start_mastergo_import(
    project_id: str,
    body: MasterGoImportRequest,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj = await require_owned_project(db, project_id, user)
    pg = await db.get(ProjectPage, body.page_id)
    if not pg or pg.project_id != proj.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标页面不存在或无权访问")
    if pg.page_type != "screen" or pg.current_version != 0 or pg.baseline_version != 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="仅允许在空白普通页面（screen）导入 MasterGo 生成 V1；已有版本页面或联调原型页不支持导入。",
        )
    if pg.is_running:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="该页面有正在运行中的生成任务，请稍后再导入 MasterGo。",
        )

    try:
        parsed = parse_mastergo_url(body.url)
    except MasterGoUrlError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=exc.message) from exc

    target_layer_id = (body.layer_id or "").strip() or parsed.resolved_layer_id
    if not target_layer_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="缺少目标画板 layer_id，请先选择要导入的画板。",
        )

    token = await _require_mastergo_token(db, user)
    if mastergo_import_manager.has_active_import(user.ldap_username):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="您当前已有进行中的 MasterGo 导入任务，请等待完成或先取消后再发起新导入。",
        )

    bundle = MasterGoBundle(
        project_id=proj.id,
        page_id=pg.id,
        user_ldap=user.ldap_username,
        state="QUEUED",
        file_id=parsed.file_id,
        page_node_id=parsed.page_id,
        layer_id=target_layer_id,
    )
    db.add(bundle)
    await db.commit()
    await db.refresh(bundle)

    mastergo_import_manager.start_background_import(
        bundle_id=bundle.id,
        user_ldap=user.ldap_username,
        project_id=proj.id,
        file_id=parsed.file_id,
        layer_id=target_layer_id,
        decrypted_token=token,
        optional_reference_image_hash=(body.optional_reference_image_hash or "").strip().lower() or None,
    )
    return serialize_bundle_out(bundle)


@router.get("/api/projects/{project_id}/mastergo/bundles/{bundle_id}", response_model=MasterGoBundleOut)
async def get_mastergo_bundle(
    project_id: str,
    bundle_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await require_owned_project(db, project_id, user)
    bundle = await db.get(MasterGoBundle, bundle_id)
    if not bundle or bundle.project_id != project_id or bundle.user_ldap != user.ldap_username:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="MasterGo 快照不存在或无权访问")
    if (
        bundle.state == "READY"
        and bundle.expires_at is not None
        and (as_utc(bundle.expires_at) or bundle.expires_at) < utcnow()
    ):
        bundle.state = "EXPIRED"
        bundle.updated_at = utcnow()
        await db.commit()
        await db.refresh(bundle)
    return serialize_bundle_out(bundle)


@router.post("/api/projects/{project_id}/mastergo/bundles/{bundle_id}/cancel", response_model=MasterGoBundleOut)
async def cancel_mastergo_bundle(
    project_id: str,
    bundle_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await require_owned_project(db, project_id, user)
    bundle = await db.get(MasterGoBundle, bundle_id)
    if not bundle or bundle.project_id != project_id or bundle.user_ldap != user.ldap_username:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="MasterGo 快照不存在或无权访问")
    if bundle.state in ("QUEUED", "FETCHING", "LOCALIZING"):
        await mastergo_import_manager.cancel_import(bundle.id, user.ldap_username, project_id)
        await db.refresh(bundle)
    return serialize_bundle_out(bundle)


@router.get("/api/pages/{page_id}/mastergo/latest-bundle", response_model=Optional[MasterGoBundleOut])
async def get_page_latest_mastergo_bundle(
    page_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj, pg = await require_owned_page(db, page_id, user)
    if pg.page_type != "screen" or pg.current_version != 0 or pg.baseline_version != 0:
        return None
    res = await db.execute(
        select(MasterGoBundle)
        .where(
            MasterGoBundle.project_id == proj.id,
            MasterGoBundle.page_id == pg.id,
            MasterGoBundle.user_ldap == user.ldap_username,
            MasterGoBundle.state == "READY",
        )
        .order_by(MasterGoBundle.created_at.desc())
        .limit(1)
    )
    bundle = res.scalar_one_or_none()
    if not bundle:
        return None
    if bundle.expires_at is not None and (as_utc(bundle.expires_at) or bundle.expires_at) < utcnow():
        bundle.state = "EXPIRED"
        bundle.updated_at = utcnow()
        await db.commit()
        return None
    return serialize_bundle_out(bundle)
