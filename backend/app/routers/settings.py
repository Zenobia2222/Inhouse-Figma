from __future__ import annotations

import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.config import settings
from app.crypto import decrypt_api_key, encrypt_api_key, mask_api_key
from app.database import get_db
from app.deconstruct import _DC_CONTRACT_PROMPT, DEFAULT_DC_GUIDANCE_PROMPT
from app.harness import HarnessSettings, clean_gateway_url, merge_harness, parse_harness
from app.models import UserSetting, utcnow
from app.routers.serializers import _as_utc
from app.runners.cc_cli import _GEN_SECURITY_CONTRACT, _default_gen_rules_prompt
from app.runners.codex_cli import CODEX_FROZEN_PROMPT_CONTRACT
from app.sanitizer import sanitize_text
from app.schemas import UserApiKeyOut, UserApiKeyUpdate, UserInfo
from app.sfs_manager import SFS_DEFAULT_RULES_PROMPT, SFS_FROZEN_CONTRACT

router = APIRouter()


# ---------------------------------------------------------------------------
# US-11: Per-User BYOK Encrypted API Key & Read-Only Runtime Config
# ---------------------------------------------------------------------------
def _effective_locked_model() -> str:
    return (settings.locked_model_id or "claude-sonnet-4-6").strip()


def _resolve_gateway(row: Optional[UserSetting]) -> str:
    return clean_gateway_url(row.gateway_base_url if row else None) or settings.llm_gateway_base_url


def _decrypt_main_key(row: Optional[UserSetting]) -> str:
    if row:
        try:
            return decrypt_api_key(row.api_key_encrypted)
        except ValueError:
            return ""
    return "" if settings.require_byok else (settings.llm_api_key or "")


def _user_settings_out(row: Optional[UserSetting]) -> UserApiKeyOut:
    harness = parse_harness(row.harness_json if row else None)
    eff_model = (row.preferred_model if row and row.preferred_model else None) or _effective_locked_model()
    eff_dc = (
        (row.deconstruct_model if row and row.deconstruct_model else None)
        or (settings.deconstruct_model_id or "").strip()
        or eff_model
    )
    engine_type = settings.protoforge_runner_engine
    is_codex = engine_type == "codex_cli"
    return UserApiKeyOut(
        configured=bool(row and row.api_key_encrypted),
        masked_key=(row.api_key_masked or None) if row else None,
        locked_model=eff_model,
        preferred_model=row.preferred_model if row else None,
        deconstruct_model=eff_dc,
        gateway_base_url=row.gateway_base_url if row else None,
        effective_gateway_base_url=_resolve_gateway(row),
        deconstruct_key_masked=row.deconstruct_api_key_masked if row else None,
        mastergo_token_configured=bool(row and row.mastergo_token_encrypted),
        mastergo_token_masked=row.mastergo_token_masked if row else None,
        harness=harness.model_dump(),
        harness_defaults=HarnessSettings().model_dump(),
        dc_default_guidance_prompt=DEFAULT_DC_GUIDANCE_PROMPT,
        dc_contract_prompt=_DC_CONTRACT_PROMPT,
        gen_default_rules_prompt="" if is_codex else _default_gen_rules_prompt(),
        gen_contract_prompt=CODEX_FROZEN_PROMPT_CONTRACT if is_codex else _GEN_SECURITY_CONTRACT,
        sfs_default_rules_prompt=SFS_DEFAULT_RULES_PROMPT,
        sfs_contract_prompt=SFS_FROZEN_CONTRACT,
        engine_type=engine_type,
        updated_at=_as_utc(row.updated_at) if row else None,
    )


@router.get("/api/user/api-key", response_model=UserApiKeyOut)
@router.get("/api/settings", response_model=UserApiKeyOut)
async def get_user_api_key(
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return _user_settings_out(await db.get(UserSetting, user.ldap_username))


@router.put("/api/user/api-key", response_model=UserApiKeyOut)
@router.put("/api/settings", response_model=UserApiKeyOut)
async def save_user_api_key(
    body: UserApiKeyUpdate,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Save per-user BYOK connection + model choices + MasterGo token + tunable harness."""
    row = await db.get(UserSetting, user.ldap_username)
    raw_key = (body.api_key or "").strip()
    has_mg_update = body.mastergo_token is not None or body.clear_mastergo_token
    if not row and not raw_key and not has_mg_update:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="首次保存请先输入您的个人 API Key")

    try:
        gw = clean_gateway_url(body.gateway_base_url) if body.gateway_base_url is not None else None
        new_harness_json: Optional[str] = None
        if body.harness is not None and not body.reset_harness:
            base = parse_harness(row.harness_json if row else None)
            new_harness_json = json.dumps(merge_harness(base, body.harness).model_dump(), ensure_ascii=False)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"配置校验失败：{sanitize_text(str(exc), 300)}")

    if not row:
        row = UserSetting(
            user_ldap=user.ldap_username,
            api_key_encrypted=encrypt_api_key(raw_key) if raw_key else "",
            api_key_masked=mask_api_key(raw_key) if raw_key else "",
        )
        db.add(row)
    elif raw_key:
        row.api_key_encrypted = encrypt_api_key(raw_key)
        row.api_key_masked = mask_api_key(raw_key)

    if body.preferred_model is not None:
        row.preferred_model = body.preferred_model.strip() or None
    if body.deconstruct_model is not None:
        row.deconstruct_model = body.deconstruct_model.strip() or None
    if gw is not None:
        row.gateway_base_url = gw or None
    if body.clear_deconstruct_key:
        row.deconstruct_api_key_encrypted = None
        row.deconstruct_api_key_masked = None
    elif body.deconstruct_api_key and body.deconstruct_api_key.strip():
        dk = body.deconstruct_api_key.strip()
        row.deconstruct_api_key_encrypted = encrypt_api_key(dk)
        row.deconstruct_api_key_masked = mask_api_key(dk)
    if body.clear_mastergo_token or (body.mastergo_token is not None and not body.mastergo_token.strip()):
        row.mastergo_token_encrypted = None
        row.mastergo_token_masked = None
    elif body.mastergo_token and body.mastergo_token.strip():
        mgt = body.mastergo_token.strip()
        row.mastergo_token_encrypted = encrypt_api_key(mgt)
        row.mastergo_token_masked = mask_api_key(mgt)
    if body.reset_harness:
        row.harness_json = None
    elif new_harness_json is not None:
        row.harness_json = new_harness_json
    row.updated_at = utcnow()
    await db.commit()
    await db.refresh(row)
    return _user_settings_out(row)
