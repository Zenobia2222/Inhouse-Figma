from __future__ import annotations

from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import (
    authenticate_ldap,
    clear_session_cookie,
    create_session_token,
    get_current_user,
    set_session_cookie,
)
from app.database import get_db
from app.harness import clean_gateway_url, parse_harness, resolve_deconstruct
from app.llm_probe import list_gateway_models, ping_model
from app.models import UserSetting
from app.routers.settings import _decrypt_main_key, _resolve_gateway
from app.schemas import LoginRequest, ModelProbeOut, ModelProbeRequest, UserInfo

router = APIRouter()
user_router = APIRouter()


# ---------------------------------------------------------------------------
# US-01: LDAP Auth
# ---------------------------------------------------------------------------
@router.post("/api/auth/login", response_model=UserInfo)
async def login(body: LoginRequest, response: Response):
    user = authenticate_ldap(body.username, body.password)
    token = create_session_token(user)
    set_session_cookie(response, token)
    return user


@router.post("/api/auth/logout")
async def logout(response: Response):
    clear_session_cookie(response)
    return {"ok": True}


@router.get("/api/auth/me", response_model=UserInfo)
async def get_me(user: UserInfo = Depends(get_current_user)):
    return user


@user_router.post("/api/user/models/probe", response_model=ModelProbeOut)
async def probe_user_models(
    body: ModelProbeRequest,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List models exposed by the user's gateway (no `model`) or ping one model (with `model`)."""
    row = await db.get(UserSetting, user.ldap_username)
    harness = parse_harness(row.harness_json if row else None)
    main_key = _decrypt_main_key(row)
    if body.target == "deconstruct":
        _, key, gateway = resolve_deconstruct(row, harness, main_key)
    else:
        key, gateway = main_key, _resolve_gateway(row)
    if body.api_key and body.api_key.strip():
        key = body.api_key.strip()
    try:
        if body.gateway_base_url and body.gateway_base_url.strip():
            gateway = clean_gateway_url(body.gateway_base_url)
        if not key:
            return ModelProbeOut(ok=False, message="尚未配置 API Key，请先输入或保存")
        if body.model and body.model.strip():
            ok, latency, proto, msg = await ping_model(gateway, key, body.model.strip(), body.protocol)
            return ModelProbeOut(ok=ok, latency_ms=latency, protocol=proto, message=msg)
        models = await list_gateway_models(gateway, key)
        return ModelProbeOut(ok=True, models=models, message=f"网关 {gateway} 共 {len(models)} 个可用模型")
    except ValueError as exc:
        return ModelProbeOut(ok=False, message=str(exc))


@user_router.delete("/api/user/api-key")
async def delete_user_api_key(
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await db.get(UserSetting, user.ldap_username)
    if row:
        await db.delete(row)
        await db.commit()
    return {"ok": True}
