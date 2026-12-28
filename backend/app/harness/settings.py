"""Preserve legacy harness validation and describe resolved user preferences."""

from __future__ import annotations

import json
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator

from app.config import MAX_RUN_TIMEOUT_SECONDS, settings
from app.crypto import decrypt_api_key
from app.models import UserSetting

# Tools a user may toggle for the Claude Code harness. Bash / Web tools are intentionally NOT offered.
SAFE_CC_TOOLS = ("Read", "Write", "Edit", "MultiEdit", "Glob", "Grep", "LS", "TodoWrite")
DEFAULT_CC_TOOLS = "Read,Write,Edit,Glob,Grep"
DEFAULT_FIDELITY_TARGET = 85
DEFAULT_OUTPUT_TOKENS = 100000
MAX_OUTPUT_TOKENS = 128000
DEFAULT_RSI_ROUNDS = 2
MAX_RSI_ROUNDS = 4


def _clean_url(v: str) -> str:
    v = (v or "").strip().rstrip("/")
    if not v:
        return ""
    if not (v.startswith("http://") or v.startswith("https://")):
        raise ValueError("网关地址必须以 http:// 或 https:// 开头")
    return v


class HarnessSettings(BaseModel):
    """Per-user tunable harness for (A) Claude Code prototype generation and (B) design-draft deconstruction."""

    # --- A. Prototype generation (Claude Code CLI) ---
    gen_max_output_tokens: int = Field(default=DEFAULT_OUTPUT_TOKENS, ge=1024, le=MAX_OUTPUT_TOKENS)
    gen_timeout_seconds: int = Field(default_factory=lambda: settings.run_timeout_seconds, ge=30, le=MAX_RUN_TIMEOUT_SECONDS)
    gen_allowed_tools: str = DEFAULT_CC_TOOLS
    gen_file_layout: Literal["four_files", "single_file"] = "four_files"
    gen_early_stop: bool = True
    gen_thinking_tokens: int = Field(default=0, ge=0, le=64000)
    gen_small_model: str = Field(default="", max_length=120)
    gen_v0_rsi_max_rounds: int = Field(default=DEFAULT_RSI_ROUNDS, ge=0, le=MAX_RSI_ROUNDS)
    # Target composite fidelity score (0-100%) required for early convergence
    gen_v0_rsi_target_score: int = Field(default=DEFAULT_FIDELITY_TARGET, ge=70, le=99)
    # Full replacement for the editable guidance-rules portion of the generation prompt
    # (anti-truncation file layout + asset-priority + viewport fidelity rules). Empty string
    # means "use the backend default" (see `default_gen_rules_prompt` in app/harness/profiles.py).
    # The frozen security/offline contract is never derived from this field.
    gen_extra_prompt: str = Field(default="", max_length=4000)

    # --- B. Design-draft deconstruction gateway override ---
    dc_gateway_base_url: str = Field(default="", max_length=256)
    # Full replacement for the editable guidance portion of the extraction system prompt
    # (business framing + granularity rules). Empty string means "use the backend default"
    # (see `DEFAULT_DC_GUIDANCE_PROMPT` in app/deconstruct.py). The frozen safety/contract
    # portion is never derived from this field — the backend always appends it verbatim.
    dc_extra_prompt: str = Field(default="", max_length=4000)

    # --- C. SFS generation (reverse-sfs skills) ---
    # Skill selection: "v12" (business-clarity style, derived from the real UIH Feishu SFS
    # sample) or "zh" (template-driven reverse-sfs-zh experiment layer).
    sfs_skill: Literal["v12", "zh"] = "v12"
    # Optional extra business rules appended after the skill body in the SFS prompt.
    # The frozen scope/template/safety rules in sfs_manager._prompt are never derived from this.
    sfs_extra_prompt: str = Field(default="", max_length=4000)

    @field_validator("gen_allowed_tools")
    @classmethod
    def _v_tools(cls, v: str) -> str:
        names = [t.strip() for t in (v or "").split(",") if t.strip()]
        kept = [t for t in names if t in SAFE_CC_TOOLS]
        return ",".join(dict.fromkeys(kept)) or DEFAULT_CC_TOOLS

    @field_validator("dc_gateway_base_url")
    @classmethod
    def _v_dc_url(cls, v: str) -> str:
        return _clean_url(v)


def parse_harness(raw_json: Optional[str]) -> HarnessSettings:
    if not raw_json:
        return HarnessSettings()
    try:
        data = json.loads(raw_json)
        if not isinstance(data, dict):
            return HarnessSettings()
        for field, limit in (("gen_timeout_seconds", MAX_RUN_TIMEOUT_SECONDS), ("gen_v0_rsi_max_rounds", MAX_RSI_ROUNDS)):
            if isinstance(data.get(field), int) and data[field] > limit:
                data[field] = limit
        known = set(HarnessSettings.model_fields)
        return HarnessSettings.model_validate({k: v for k, v in data.items() if k in known})
    except Exception:
        return HarnessSettings()


def merge_harness(existing: HarnessSettings, patch: dict[str, Any]) -> HarnessSettings:
    known = set(HarnessSettings.model_fields)
    merged = {**existing.model_dump(), **{k: v for k, v in (patch or {}).items() if k in known}}
    return HarnessSettings.model_validate(merged)


def clean_gateway_url(v: Optional[str]) -> str:
    return _clean_url(v or "")


def resolve_deconstruct(
    row: Optional[UserSetting],
    harness: HarnessSettings,
    main_key: str,
    *,
    gateway_override: Optional[str] = None,
) -> tuple[str, str, str]:
    trusted_gateway = clean_gateway_url(settings.llm_gateway_base_url)
    custom_gateway = (
        clean_gateway_url(gateway_override)
        or harness.dc_gateway_base_url
        or clean_gateway_url(row.gateway_base_url if row else None)
    )
    gateway = custom_gateway or trusted_gateway
    user_model = row.deconstruct_model if row and row.deconstruct_model else None
    model_id = (
        user_model
        or settings.deconstruct_model_id
        or (row.preferred_model if row and row.preferred_model else None)
        or settings.locked_model_id
        or "claude-sonnet-4-6"
    ).strip()
    key = ""
    if row and row.deconstruct_api_key_encrypted:
        try:
            key = decrypt_api_key(row.deconstruct_api_key_encrypted)
        except ValueError:
            key = ""
    if (
        not key
        and settings.deconstruct_api_key
        and (not custom_gateway or custom_gateway == trusted_gateway)
        and not user_model
        and settings.deconstruct_model_id
        and model_id == settings.deconstruct_model_id.strip()
    ):
        key = settings.deconstruct_api_key
    effective_main_key = main_key
    if (
        not (row and row.api_key_encrypted)
        and settings.llm_api_key
        and main_key == settings.llm_api_key
        and custom_gateway
        and custom_gateway != trusted_gateway
    ):
        effective_main_key = ""
    return model_id, (key or effective_main_key).strip(), gateway


class HarnessCapabilities(BaseModel):
    """Features the selected engine and model expose to settings clients."""

    supports_vision: bool = False
    supports_tools: bool = False
    supports_structured_output: bool = False
    supports_reasoning_effort: bool = False
    supports_resume: bool = False


class EffectiveSettings(BaseModel):
    """Keep the stored preference separate from display and execution defaults."""

    explicit_model: str | None = None
    effective_model: str
    default_model: str
    explicit_deconstruct_model: str | None = None
    effective_deconstruct_model: str | None = None
    default_deconstruct_model: str | None = None
    capabilities: HarnessCapabilities = Field(default_factory=HarnessCapabilities)
