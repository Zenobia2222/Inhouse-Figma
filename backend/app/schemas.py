from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional
from pydantic import BaseModel, Field


# --- Auth ---
class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=128)


class UserInfo(BaseModel):
    ldap_username: str
    display_name: str
    auth_mode: str


# --- Model Config ---
ApiProtocol = Literal["chat-completions", "responses", "anthropic-messages"]


class ModelConfigOut(BaseModel):
    engine_type: Literal["dsh_gateway", "dsh_cli", "cc_cli"]
    protocol: ApiProtocol = "chat-completions"
    model_name: str
    gateway_base_url: str
    supports_vision: bool
    max_tokens: int = 32768
    timeout_seconds: int = 600
    temperature: Optional[str] = "0.4"
    api_key_configured: bool
    updated_by: str
    updated_at: datetime


class ModelConfigUpdate(BaseModel):
    engine_type: Literal["dsh_gateway", "dsh_cli", "cc_cli"]
    protocol: ApiProtocol = "chat-completions"
    model_name: str = Field(..., min_length=1, max_length=120)
    gateway_base_url: str = Field(..., min_length=1, max_length=256)
    supports_vision: bool
    max_tokens: int = Field(default=32768, ge=1024, le=1000000)
    timeout_seconds: int = Field(default=600, ge=15, le=3600)
    temperature: Optional[str] = Field(default="0.4", max_length=16)
    # Write-only optional override stored strictly server-side; NEVER echoed back
    api_key: Optional[str] = Field(default=None, max_length=4096)


class ModelGatewayTestRequest(BaseModel):
    gateway_base_url: str = Field(..., min_length=1, max_length=256)
    api_key: Optional[str] = Field(default=None, max_length=4096)


class ModelGatewayTestOut(BaseModel):
    ok: bool
    latency_ms: int
    message: str
    models: list[str] = Field(default_factory=list)


class ImportHtmlRequest(BaseModel):
    filename: str = Field(default="imported.html", max_length=160)
    html: str = Field(..., min_length=20, max_length=4_000_000)


class ImportHtmlOut(BaseModel):
    project: "ProjectOut"
    version: "ProjectVersionOut"
    warnings: list[str] = Field(default_factory=list)


# --- Projects ---
class ProjectCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)


class ProjectRename(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)


class ProjectOut(BaseModel):
    id: str
    owner_ldap: str
    name: str
    session_id: Optional[str] = None
    current_version: int
    baseline_version: int
    pending_revert_note: Optional[str] = None
    is_running: bool
    active_run_id: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class ProjectVersionOut(BaseModel):
    id: str
    project_id: str
    version_num: int
    parent_version: int = 0
    referenced_hashes: list[str]
    run_id: Optional[str] = None
    prompt_summary: str
    has_external_assets: bool
    created_at: datetime


class SetBaselineRequest(BaseModel):
    version_num: int = Field(..., ge=1)


# --- User BYOK & Runtime Config (US-11) ---
class UserApiKeyOut(BaseModel):
    configured: bool
    masked_key: Optional[str] = None
    locked_model: str
    engine_type: str
    updated_at: Optional[datetime] = None


class UserApiKeyUpdate(BaseModel):
    api_key: str = Field(..., min_length=8, max_length=4096)


class RuntimeConfigOut(BaseModel):
    engine_type: str
    locked_model: str
    task_timeout_sec: int
    max_concurrent_runs: int
    asr_configured: bool
    require_byok: bool


class AsrTranscribeOut(BaseModel):
    text: str


# --- M3 Experiment Profiles & M4 Ops Metrics ---
class ProfileOut(BaseModel):
    id: str
    name: str
    tagline: str
    theme_hint: str
    has_plugin: bool


class UserOpsStat(BaseModel):
    user_ldap: str
    total_runs: int
    success_runs: int
    failed_runs: int
    success_rate: float
    avg_duration_sec: float


class OpsMetricsOut(BaseModel):
    active_slots: int
    max_concurrent_runs: int
    total_projects: int
    total_versions: int
    total_runs: int
    success_rate: float
    engine_type: str
    locked_model: str
    claude_cli_available: bool
    dsh_cli_available: bool
    loaded_profiles: int
    per_user: list[UserOpsStat] = Field(default_factory=list)


# --- Shared Elements ---
class ElementUploadOut(BaseModel):
    image_hash: str
    image_url: str
    width: int
    height: int
    size_bytes: int


class ElementCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)
    category: str = Field(default="通用控件", max_length=48)
    purpose: str = Field(default="", max_length=600)
    behavior: str = Field(default="", max_length=600)
    description: str = Field(default="", max_length=2000)
    image_hash: str = Field(..., min_length=32, max_length=64)


class ElementUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=60)
    category: Optional[str] = Field(default=None, max_length=48)
    purpose: Optional[str] = Field(default=None, max_length=600)
    behavior: Optional[str] = Field(default=None, max_length=600)
    description: Optional[str] = Field(default=None, max_length=2000)
    image_hash: Optional[str] = Field(default=None, min_length=32, max_length=64)


class ElementOut(BaseModel):
    id: str
    name: str
    category: str
    purpose: str = ""
    behavior: str = ""
    description: str
    image_hash: str
    image_url: str
    creator_ldap: str
    can_edit: bool
    version: int
    is_preset: bool
    created_at: datetime
    updated_at: datetime


# --- Runs & StandardTraceEvent ---
class RunCreate(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=5000)
    element_ids: list[str] = Field(default_factory=list, max_length=12)
    base_version: Optional[int] = Field(default=None, ge=0)
    auto_match_elements: bool = True
    profile_id: Optional[str] = Field(default="clinical-dark", max_length=64)
    mode: Literal["auto", "revise", "create", "redesign"] = "auto"
    viewport_width: int = Field(default=1440, ge=320, le=3840)
    viewport_height: int = Field(default=900, ge=320, le=2160)


class RunRetryRequest(BaseModel):
    exclude_element_ids: list[str] = Field(default_factory=list)


class StandardTraceEvent(BaseModel):
    run_id: str
    seq: int = Field(..., ge=1)
    card_type: Literal["thinking", "read", "edit", "validate"]
    status: Literal["running", "success", "error"]
    title: str
    detail: str = ""
    duration_ms: int = 0
    timestamp: str


class AttachedElementSnapshot(BaseModel):
    element_id: str
    name: str
    category: str = ""
    description: str = ""
    image_hash: str
    image_url: str
    auto_matched: bool = False


class RunOut(BaseModel):
    id: str
    project_id: str
    user_ldap: str
    prompt: str
    element_ids: list[str]
    attached_elements: list[AttachedElementSnapshot]
    baseline_version: int
    result_version: Optional[int] = None
    status: Literal["running", "success", "failed", "timeout", "cancelled"]
    error_code: Optional[str] = None
    error_message_safe: Optional[str] = None
    events: list[StandardTraceEvent] = Field(default_factory=list)
    created_at: datetime
    finished_at: Optional[datetime] = None
