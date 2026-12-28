"""Manage user API credentials and model gateway settings."""

from __future__ import annotations

import json
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.config import settings
from app.crypto import decrypt_api_key, encrypt_api_key, mask_api_key
from app.database import get_db
from app.harness import (
    CODEX_FROZEN_PROMPT_CONTRACT,
    DC_CONTRACT_PROMPT,
    DEFAULT_DC_GUIDANCE_PROMPT,
    EffectiveSettings,
    HarnessCapabilities,
    HarnessSettings,
    clean_gateway_url,
    merge_harness,
    parse_harness,
    resolve_model_profile,
)
from app.models import UserSetting, utcnow
from app.routers.serializers import as_utc
from app.sanitizer import sanitize_text
from app.schemas import UserApiKeyOut, UserApiKeyUpdate, UserInfo
from app.sfs_manager import SFS_DEFAULT_RULES_PROMPT, SFS_FROZEN_CONTRACT

router = APIRouter()


# ---------------------------------------------------------------------------
# US-11: Per-User BYOK Encrypted API Key & Read-Only Runtime Config
# ---------------------------------------------------------------------------
def effective_locked_model() -> str:
    return settings.codex_model_id


def resolve_gateway(row: Optional[UserSetting]) -> str:
    return clean_gateway_url(row.gateway_base_url if row else None) or settings.llm_gateway_base_url


def decrypt_main_key(row: Optional[UserSetting]) -> str:
    if row:
        try:
            return decrypt_api_key(row.api_key_encrypted)
        except ValueError:
            return ""
    return "" if settings.require_byok else (settings.llm_api_key or "")


def _user_settings_out(row: Optional[UserSetting]) -> UserApiKeyOut:
    harness = parse_harness(row.harness_json if row else None)
    explicit = ((row.preferred_model or "").strip() or None) if row else None
    default = effective_locked_model()
    profile = resolve_model_profile(explicit or default)
    capabilities = HarnessCapabilities(
        supports_vision=profile.supports_vision,
        supports_tools=profile.supports_tools,
        supports_structured_output=profile.supports_structured_output,
        supports_reasoning_effort=bool(profile.reasoning_effort),
        supports_resume=True,
    )
    explicit_dc = ((row.deconstruct_model or "").strip() or None) if row else None
    default_dc = (settings.deconstruct_model_id or "").strip() or explicit or default
    eff_dc = explicit_dc or default_dc
    effective = EffectiveSettings(
        explicit_model=explicit,
        default_model=default,
        effective_model=profile.model_id,
        explicit_deconstruct_model=explicit_dc,
        effective_deconstruct_model=eff_dc,
        default_deconstruct_model=default_dc,
        capabilities=capabilities,
    )
    return UserApiKeyOut(
        configured=bool(row and row.api_key_encrypted),
        masked_key=(row.api_key_masked or None) if row else None,
        locked_model=default,
        effective_settings=effective,
        capabilities=capabilities,
        runner_engine="codex_cli",
        codex_frozen_prompt_contract=CODEX_FROZEN_PROMPT_CONTRACT,
        preferred_model=row.preferred_model if row else None,
        deconstruct_model=eff_dc,
        gateway_base_url=row.gateway_base_url if row else None,
        effective_gateway_base_url=resolve_gateway(row),
        deconstruct_key_masked=row.deconstruct_api_key_masked if row else None,
        mastergo_token_configured=bool(row and row.mastergo_token_encrypted),
        mastergo_token_masked=row.mastergo_token_masked if row else None,
        harness=harness.model_dump(),
        harness_defaults=HarnessSettings().model_dump(),
        dc_default_guidance_prompt=DEFAULT_DC_GUIDANCE_PROMPT,
        dc_contract_prompt=DC_CONTRACT_PROMPT,
        gen_default_rules_prompt="",
        gen_contract_prompt=CODEX_FROZEN_PROMPT_CONTRACT,
        sfs_default_rules_prompt=SFS_DEFAULT_RULES_PROMPT,
        sfs_contract_prompt=SFS_FROZEN_CONTRACT,
        engine_type="codex_cli",
        updated_at=as_utc(row.updated_at) if row else None,
    )


@router.get("/api/user/api-key", response_model=UserApiKeyOut)
@router.get("/api/settings", response_model=UserApiKeyOut)
async def get_user_api_key(
    user: Annotated[UserInfo, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    return _user_settings_out(await db.get(UserSetting, user.ldap_username))


@router.put("/api/user/api-key", response_model=UserApiKeyOut)
@router.put("/api/settings", response_model=UserApiKeyOut)
async def save_user_api_key(
    body: UserApiKeyUpdate,
    user: Annotated[UserInfo, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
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
            # Retain untouched historical values, including options no longer exposed.
            try:
                stored = json.loads(row.harness_json) if row and row.harness_json else {}
            except ValueError:
                stored = {}
            merged = merge_harness(base, body.harness).model_dump()
            if isinstance(stored, dict):
                merged.update({key: value for key, value in stored.items() if key not in body.harness or key not in merged})
            new_harness_json = json.dumps(merged, ensure_ascii=False)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"配置校验失败：{sanitize_text(str(exc), 300)}") from exc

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
