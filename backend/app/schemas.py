from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from app.harness.settings import EffectiveSettings, HarnessCapabilities

MAX_IMPORT_HTML_CHARS = 10 * 1024 * 1024


# --- Auth ---
class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=128)


class UserInfo(BaseModel):
    ldap_username: str
    display_name: str
    auth_mode: str


class ImportHtmlRequest(BaseModel):
    filename: str = Field(default="imported.html", max_length=160)
    html: str = Field(..., min_length=20, max_length=MAX_IMPORT_HTML_CHARS)


class ImportHtmlOut(BaseModel):
    project: "ProjectOut"
    page: Optional["PageOut"] = None
    version: "ProjectVersionOut"
    warnings: list[str] = Field(default_factory=list)


# --- Projects ---
class ProjectCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)


class ProjectRename(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)


class PageCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)


class PageRename(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)


class PageOut(BaseModel):
    origin_kind: Literal["manual", "assembly"] = "manual"
    id: str
    project_id: str
    name: str
    slug: str
    page_type: Literal["screen", "flow"] = "screen"
    sort_order: int = 0
    session_id: Optional[str] = None
    current_version: int = 0
    baseline_version: int = 0
    pending_revert_note: Optional[str] = None
    is_running: bool = False
    active_run_id: Optional[str] = None
    created_at: datetime
    updated_at: datetime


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
    pages: list[PageOut] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class ProjectVersionOut(BaseModel):
    id: str
    project_id: str
    page_id: Optional[str] = None
    version_num: int
    parent_version: int = 0
    referenced_hashes: list[str]
    run_id: Optional[str] = None
    prompt_summary: str
    commit_message: str = ""
    suggested_commit_message: str = ""
    has_external_assets: bool
    created_at: datetime


class DeletePageVersionOut(BaseModel):
    deleted_version_num: int
    page: PageOut
    versions: list[ProjectVersionOut]


class CommitMessageUpdate(BaseModel):
    commit_message: str = Field(default="", max_length=200)

    @field_validator("commit_message", mode="before")
    @classmethod
    def _normalize_commit_message(cls, v: object) -> str:
        if v is None:
            return ""
        text = str(v)
        text = re.sub(r"[\r\n\t]+", " ", text).strip()
        return text


class SetBaselineRequest(BaseModel):
    version_num: int = Field(..., ge=1)


# --- User BYOK & Runtime Config (US-11) ---
class UserApiKeyOut(BaseModel):
    effective_settings: Optional[EffectiveSettings] = None
    capabilities: Optional[HarnessCapabilities] = None
    runner_engine: Optional[str] = None
    codex_frozen_prompt_contract: Optional[str] = None
    configured: bool
    masked_key: Optional[str] = None
    locked_model: str
    preferred_model: Optional[str] = None
    deconstruct_model: Optional[str] = None
    gateway_base_url: Optional[str] = None
    effective_gateway_base_url: str = ""
    deconstruct_key_masked: Optional[str] = None
    mastergo_token_configured: bool = False
    mastergo_token_masked: Optional[str] = None
    harness: dict = Field(default_factory=dict)
    harness_defaults: dict = Field(default_factory=dict)
    dc_default_guidance_prompt: str = ""
    dc_contract_prompt: str = ""
    gen_default_rules_prompt: str = ""
    gen_contract_prompt: str = ""
    sfs_default_rules_prompt: str = ""
    sfs_contract_prompt: str = ""
    engine_type: str
    updated_at: Optional[datetime] = None


class UserApiKeyUpdate(BaseModel):
    api_key: Optional[str] = Field(default=None, min_length=8, max_length=4096)
    preferred_model: Optional[str] = Field(default=None, max_length=120)
    deconstruct_model: Optional[str] = Field(default=None, max_length=120)
    gateway_base_url: Optional[str] = Field(default=None, max_length=256)
    deconstruct_api_key: Optional[str] = Field(default=None, min_length=8, max_length=4096)
    clear_deconstruct_key: bool = False
    mastergo_token: Optional[str] = Field(default=None, max_length=4096)
    clear_mastergo_token: bool = False
    harness: Optional[dict] = None
    reset_harness: bool = False


class ModelProbeRequest(BaseModel):
    target: Literal["generation", "deconstruct"] = "generation"
    api_key: Optional[str] = Field(default=None, max_length=4096)
    gateway_base_url: Optional[str] = Field(default=None, max_length=256)
    model: Optional[str] = Field(default=None, max_length=120)
    protocol: Literal["auto", "openai", "responses"] = "auto"

    @field_validator("protocol", mode="before")
    @classmethod
    def _normalize_legacy_protocol(cls, value: object) -> object:
        if isinstance(value, str) and value.strip().lower().startswith("anthropic"):
            return "auto"
        return value


class ModelProbeOut(BaseModel):
    ok: bool
    models: list[str] = Field(default_factory=list)
    latency_ms: int = 0
    protocol: str = ""
    message: str = ""


class RuntimeConfigOut(BaseModel):
    codex_cli_available: bool = False
    chromium_available: bool = False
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
    codex_cli_available: bool = False
    chromium_available: bool = False
    active_slots: int
    max_concurrent_runs: int
    total_projects: int
    total_versions: int
    total_runs: int
    success_rate: float
    engine_type: str
    locked_model: str
    claude_cli_available: bool
    loaded_profiles: int
    per_user: list[UserOpsStat] = Field(default_factory=list)


# --- Shared Elements ---
class ElementUploadOut(BaseModel):
    image_hash: str
    image_url: str
    width: int
    height: int
    size_bytes: int


ElementKind = Literal["control", "texture"]
VisualRoleTarget = Literal["texture", "button", "textbox"]


class ElementCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)
    category: str = Field(default="通用控件", max_length=48)
    purpose: str = Field(default="", max_length=600)
    behavior: str = Field(default="", max_length=600)
    appearance_desc: Optional[str] = Field(default=None, max_length=600)
    effect_desc: Optional[str] = Field(default=None, max_length=600)
    interaction_desc: Optional[str] = Field(default=None, max_length=600)
    base_width: Optional[int] = Field(default=None, ge=1, le=4096)
    base_height: Optional[int] = Field(default=None, ge=1, le=4096)
    element_kind: Optional[ElementKind] = None
    description: str = Field(default="", max_length=2000)
    image_hash: str = Field(..., min_length=32, max_length=64)


class ElementUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=60)
    category: Optional[str] = Field(default=None, max_length=48)
    purpose: Optional[str] = Field(default=None, max_length=600)
    behavior: Optional[str] = Field(default=None, max_length=600)
    appearance_desc: Optional[str] = Field(default=None, max_length=600)
    effect_desc: Optional[str] = Field(default=None, max_length=600)
    interaction_desc: Optional[str] = Field(default=None, max_length=600)
    base_width: Optional[int] = Field(default=None, ge=1, le=4096)
    base_height: Optional[int] = Field(default=None, ge=1, le=4096)
    element_kind: Optional[ElementKind] = None
    description: Optional[str] = Field(default=None, max_length=2000)
    image_hash: Optional[str] = Field(default=None, min_length=32, max_length=64)


class ElementOut(BaseModel):
    id: str
    name: str
    category: str
    purpose: str = ""
    behavior: str = ""
    appearance_desc: Optional[str] = None
    effect_desc: Optional[str] = None
    interaction_desc: Optional[str] = None
    base_width: Optional[int] = None
    base_height: Optional[int] = None
    element_kind: Optional[ElementKind] = None
    description: str
    image_hash: str
    image_url: str
    file_ext: str = "png"
    creator_ldap: str
    can_edit: bool
    version: int
    is_preset: bool
    created_at: datetime
    updated_at: datetime


# --- Phase 2.0: Design Draft Element Deconstruction ---
class CropRect(BaseModel):
    x: int = Field(..., ge=0, le=8192)
    y: int = Field(..., ge=0, le=8192)
    w: int = Field(..., ge=4, le=8192)
    h: int = Field(..., ge=4, le=8192)


class BBoxRel(BaseModel):
    x_pct: float = Field(..., ge=0.0, le=100.0)
    y_pct: float = Field(..., ge=0.0, le=100.0)
    w_pct: float = Field(..., gt=0.0, le=100.0)
    h_pct: float = Field(..., gt=0.0, le=100.0)


class DeconstructImageOut(BaseModel):
    raw_hash: str
    source_hash: str
    width: int
    height: int
    image_url: str
    size_bytes: int


class DeconstructExtractRequest(BaseModel):
    source_hash: str = Field(..., min_length=64, max_length=64)


class DeconstructItemOut(BaseModel):
    temp_id: str
    name: str
    category: str
    rect: CropRect
    appearance_desc: str = ""
    effect_desc: str = ""
    interaction_desc: str = ""
    base_width: int
    base_height: int
    matched_element_id: Optional[str] = None
    match_confidence: Optional[Literal["high", "medium"]] = None
    match_reason: Optional[str] = None
    element_kind: ElementKind = "control"
    matched_element_kind: Optional[ElementKind] = None


class DeconstructExtractOut(BaseModel):
    source_hash: str
    width: int
    height: int
    items: list[DeconstructItemOut]
    model: str
    latency_ms: int
    repaired: bool = False
    warnings: list[str] = Field(default_factory=list)


class DeconstructJobCreate(DeconstructExtractRequest):
    pass


class DeconstructJobOut(BaseModel):
    id: str
    project_id: str
    owner_ldap: str
    source_hash: str
    status: Literal["running", "success", "failed", "cancelled"]
    model: str
    last_seq: int
    result: Optional[DeconstructExtractOut] = None
    error_code: Optional[str]
    error_message: Optional[str]
    created_at: datetime
    started_at: datetime
    finished_at: Optional[datetime]


class DeconstructCropItemIn(BaseModel):
    temp_id: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=60)
    category: str = Field(default="设计稿拆解", max_length=48)
    rect: CropRect
    appearance_desc: str = Field(default="", max_length=600)
    effect_desc: str = Field(default="", max_length=600)
    interaction_desc: str = Field(default="", max_length=600)
    base_width: int = Field(..., ge=1, le=8192)
    base_height: int = Field(..., ge=1, le=8192)
    element_kind: ElementKind = "control"


class DeconstructCropRequest(BaseModel):
    source_hash: str = Field(..., min_length=64, max_length=64)
    items: list[DeconstructCropItemIn] = Field(..., min_length=1, max_length=50)


class CroppedAssetOut(BaseModel):
    temp_id: str
    crop_hash: str
    image_url: str
    name: str
    category: str
    appearance_desc: str = ""
    effect_desc: str = ""
    interaction_desc: str = ""
    base_width: int
    base_height: int
    width: int
    height: int
    bbox_rel: BBoxRel
    element_kind: ElementKind = "control"


class DeconstructCropOut(BaseModel):
    source_hash: str
    crops: list[CroppedAssetOut]


class DeconstructPromoteRequest(BaseModel):
    crop_hash: str = Field(..., min_length=64, max_length=64)
    name: str = Field(..., min_length=1, max_length=60)
    category: str = Field(default="通用控件", max_length=48)
    appearance_desc: str = Field(default="", max_length=600)
    effect_desc: str = Field(default="", max_length=600)
    interaction_desc: str = Field(default="", max_length=600)
    base_width: Optional[int] = Field(default=None, ge=1, le=4096)
    base_height: Optional[int] = Field(default=None, ge=1, le=4096)
    purpose: str = Field(default="", max_length=600)
    behavior: str = Field(default="", max_length=600)
    description: str = Field(default="", max_length=2000)
    element_kind: ElementKind = "control"


class DeconstructFinalizeKindItem(BaseModel):
    element_id: str = Field(..., min_length=1, max_length=64)
    element_kind: ElementKind = "control"


class DeconstructFinalizeKindsRequest(BaseModel):
    items: list[DeconstructFinalizeKindItem] = Field(default_factory=list, max_length=100)


class PrivateAssetIn(BaseModel):
    crop_hash: str = Field(..., min_length=64, max_length=64)
    name: str = Field(..., min_length=1, max_length=60)
    category: str = Field(default="设计稿拆解", max_length=48)
    appearance_desc: str = Field(default="", max_length=600)
    effect_desc: str = Field(default="", max_length=600)
    interaction_desc: str = Field(default="", max_length=600)
    base_width: Optional[int] = Field(default=None, ge=1, le=8192)
    base_height: Optional[int] = Field(default=None, ge=1, le=8192)
    bbox_rel: Optional[BBoxRel] = None
    element_kind: ElementKind = "control"


class TargetComponentIn(BaseModel):
    pf_id: str = Field(..., min_length=1, max_length=64)
    component_name: str = Field(default="", max_length=120)
    tag: str = Field(default="", max_length=32)
    width: Optional[int] = Field(default=None, ge=0, le=8192)
    height: Optional[int] = Field(default=None, ge=0, le=8192)
    x: Optional[int] = Field(default=None, ge=-4000, le=8192)
    y: Optional[int] = Field(default=None, ge=-4000, le=8192)
    text_preview: str = Field(default="", max_length=200)
    outer_html: str = Field(default="", max_length=30000)
    data_action: str = Field(default="", max_length=120)


class SfsRunCreate(BaseModel):
    source: Literal["latest", "version", "html", "folder", "selection"]
    version_num: Optional[int] = Field(default=None, ge=1)
    include_session: bool = False
    instruction: str = Field(default="", max_length=4000)
    targets: list[TargetComponentIn] = Field(default_factory=list, max_length=500)
    # Per-run skill override: "v12" (business-clarity style) or "zh" (fixed template).
    # None = use the user's harness default (sfs_skill).
    skill_override: Optional[Literal["v12", "zh"]] = None


class SfsRunOut(BaseModel):
    id: str
    project_id: str
    page_id: Optional[str] = None
    source: Literal["latest", "version", "html", "folder", "selection"]
    version_num: Optional[int] = None
    include_session: bool
    instruction: str
    status: Literal["running", "success", "failed", "cancelled"]
    markdown: Optional[str] = None
    facts: Optional[dict] = None
    manifest: Optional[dict] = None
    warnings: list[str] = Field(default_factory=list)
    events: list[StandardTraceEvent] = Field(default_factory=list)
    error_message_safe: Optional[str] = None
    created_at: datetime
    finished_at: Optional[datetime] = None


class SfsDonePayload(BaseModel):
    run_id: str
    status: Literal["running", "success", "failed", "cancelled"]
    markdown: Optional[str] = None
    warnings: list[str] = Field(default_factory=list)
    error_message_safe: Optional[str] = None


# --- Runs & StandardTraceEvent ---
class StandardTraceEvent(BaseModel):
    rsi_stage: Optional[str] = None
    run_id: str
    seq: int = Field(..., ge=1)
    card_type: Literal["thinking", "read", "edit", "validate"]
    status: Literal["running", "success", "error"]
    title: str
    detail: str = ""
    duration_ms: int = 0
    timestamp: str


class SharedPlacementIn(BaseModel):
    interaction_desc: str = Field(default="", max_length=600)
    appearance_desc: str = Field(default="", max_length=600)
    effect_desc: str = Field(default="", max_length=600)
    instance_id: str = Field(min_length=1, max_length=128)
    element_id: str = Field(min_length=1, max_length=128)
    element_kind: ElementKind
    bbox_rel: BBoxRel

    @model_validator(mode="after")
    def within_reference(self):
        box = self.bbox_rel
        if box.x_pct + box.w_pct > 100 + 1e-8 or box.y_pct + box.h_pct > 100 + 1e-8:
            raise ValueError("共享图元框超出设计稿边界")
        return self


class ReferenceDesignInput(BaseModel):
    source: Literal["library", "temp"] = "temp"
    image_hash: str = Field(..., min_length=64, max_length=64)
    design_version_id: Optional[str] = None
    name: Optional[str] = Field(default=None, max_length=120)


class RunCreate(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=5000)
    element_ids: list[str] = Field(default_factory=list, max_length=50)
    shared_placements: list[SharedPlacementIn] = Field(default_factory=list, max_length=50)
    private_assets: list[PrivateAssetIn] = Field(default_factory=list, max_length=50)
    target_components: list[TargetComponentIn] = Field(default_factory=list, max_length=50)
    reference_designs: list[ReferenceDesignInput] = Field(default_factory=list, max_length=3)
    reference_image_hash: Optional[str] = Field(default=None, min_length=64, max_length=64)
    reference_image_hashes: list[str] = Field(
        default_factory=list, max_length=12, description="仅兼容旧客户端请求，新请求使用 reference_designs。"
    )
    source_page_ids: list[str] = Field(default_factory=list, max_length=20)
    base_version: Optional[int] = Field(default=None, ge=0)
    auto_match_elements: bool = True
    profile_id: Optional[str] = Field(default="clinical-dark", max_length=64)
    mode: Literal["auto", "revise", "create", "redesign"] = "auto"
    viewport_width: int = Field(default=1920, ge=320, le=3840)
    viewport_height: int = Field(default=1200, ge=320, le=2160)
    mastergo_bundle_id: Optional[str] = Field(default=None, max_length=48)


class RunRetryRequest(BaseModel):
    exclude_element_ids: list[str] = Field(default_factory=list)


class AttachedElementSnapshot(BaseModel):
    viewport_width: Optional[int] = None
    viewport_height: Optional[int] = None
    element_id: str
    instance_id: Optional[str] = None
    source: Literal["shared", "private_crop", "canvas_target", "reference_design"] = "shared"
    name: str
    category: str = ""
    description: str = ""
    image_hash: str = ""
    image_url: str = ""
    design_asset_id: Optional[str] = None
    design_version_id: Optional[str] = None
    design_version_num: Optional[int] = None
    design_name: Optional[str] = None
    version_label: Optional[str] = None
    latest_version_num: Optional[int] = None
    auto_matched: bool = False
    appearance_desc: Optional[str] = None
    effect_desc: Optional[str] = None
    interaction_desc: Optional[str] = None
    base_width: Optional[int] = None
    base_height: Optional[int] = None
    bbox_rel: Optional[BBoxRel] = None
    element_kind: ElementKind = "control"


class RunOut(BaseModel):
    run_kind: Literal["prototype", "assembly"] = "prototype"
    assembly_plan_id: Optional[str] = None
    id: str
    project_id: str
    page_id: Optional[str] = None
    user_ldap: str
    prompt: str
    mode: Literal["auto", "revise", "create", "redesign"] = "auto"
    element_ids: list[str]
    attached_elements: list[AttachedElementSnapshot]
    source_page_ids: list[str] = Field(default_factory=list)
    mastergo_bundle_id: Optional[str] = None
    baseline_version: int
    result_version: Optional[int] = None
    status: Literal["running", "success", "failed", "timeout", "cancelled"]
    error_code: Optional[str] = None
    error_message_safe: Optional[str] = None
    events: list[StandardTraceEvent] = Field(default_factory=list)
    created_at: datetime
    finished_at: Optional[datetime] = None


# --- Phase 4: Per-Project Design Pool (US-3) ---
class ProjectDesignOut(BaseModel):
    id: str
    project_id: str
    page_id: Optional[str] = None
    name: str
    image_hash: str
    width: int
    height: int
    sort_order: int = 0
    image_url: str
    created_at: datetime


class ProjectDesignRename(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)


# --- Phase 5: MasterGo MCP Direct Import ---
MasterGoBundleState = Literal[
    "QUEUED",
    "FETCHING",
    "LOCALIZING",
    "READY",
    "GENERATING",
    "CONSUMED",
    "FAILED",
    "CANCELLED",
    "EXPIRED",
    "CLEANED",
]


class MasterGoPagesRequest(BaseModel):
    url: str = Field(..., min_length=1, max_length=2048)


class MasterGoLayerItem(BaseModel):
    id: str
    name: str
    type: str = "FRAME"
    width: int = 0
    height: int = 0


class MasterGoPagesOut(BaseModel):
    file_id: str
    page_id: Optional[str] = None
    resolved_layer_id: Optional[str] = None
    layers: list[MasterGoLayerItem] = Field(default_factory=list)


class MasterGoImportRequest(BaseModel):
    url: str = Field(..., min_length=1, max_length=2048)
    page_id: str = Field(..., min_length=1, max_length=40)
    layer_id: Optional[str] = Field(default=None, max_length=64)
    optional_reference_image_hash: Optional[str] = Field(default=None, max_length=64)


class MasterGoBundleOut(BaseModel):
    id: str
    project_id: str
    page_id: str
    state: MasterGoBundleState
    file_id: str
    page_node_id: Optional[str] = None
    layer_id: str
    frame_name: str = ""
    canvas_width: int = 1920
    canvas_height: int = 1200
    reference_image_hash: Optional[str] = None
    reference_source: Literal["none", "mcp_render", "user_upload"] = "none"
    section_count: int = 0
    asset_count: int = 0
    png_count: int = 0
    svg_count: int = 0
    missing_fonts: list[str] = Field(default_factory=list)
    degraded_warnings: list[str] = Field(default_factory=list)
    prefill_prompt: str = ""
    manifest_digest: Optional[str] = None
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    expires_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


# --- Phase 6: Team Shared Design Library ---
class DesignLibraryProjectCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)
    sort_order: int = Field(default=0, ge=0, le=10000)


class DesignLibraryProjectUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    description: Optional[str] = Field(default=None, max_length=1000)
    sort_order: Optional[int] = Field(default=None, ge=0, le=10000)


class DesignLibraryProjectOut(BaseModel):
    id: str
    name: str
    description: str = ""
    creator_ldap: str
    can_delete: bool = False
    sort_order: int = 0
    folder_count: int = 0
    asset_count: int = 0
    created_at: datetime
    updated_at: datetime


class DesignLibraryFolderCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    sort_order: int = Field(default=0, ge=0, le=10000)


class DesignLibraryFolderUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    sort_order: Optional[int] = Field(default=None, ge=0, le=10000)


class DesignLibraryFolderOut(BaseModel):
    id: str
    library_project_id: str
    name: str
    creator_ldap: str
    can_delete: bool = False
    sort_order: int = 0
    asset_count: int = 0
    created_at: datetime
    updated_at: datetime


class DesignAssetVersionOut(BaseModel):
    id: str
    asset_id: str
    version_num: int
    version_label: str = ""
    note: str = ""
    image_hash: str
    image_url: str
    thumb_url: str
    width: int
    height: int
    file_size: int
    uploader_ldap: str
    mastergo_url: Optional[str] = None
    is_latest: bool = False
    can_delete: bool = False
    created_at: datetime


class DesignAssetUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    folder_id: Optional[str] = None


class DesignAssetOut(BaseModel):
    id: str
    library_project_id: str
    library_project_name: str = ""
    folder_id: Optional[str] = None
    folder_name: str = "未分类"
    name: str
    creator_ldap: str
    can_delete: bool = False
    version_count: int = 0
    latest_version_num: int = 0
    latest_version: Optional[DesignAssetVersionOut] = None
    created_at: datetime
    updated_at: datetime


class DesignAssetDetailOut(DesignAssetOut):
    versions: list[DesignAssetVersionOut] = Field(default_factory=list)


class ReferenceUploadOut(BaseModel):
    image_hash: str
    image_url: str
    width: int
    height: int
    file_size: int
    name: str


# --- Assembly workbench ---
class AssemblySourceSnapshot(BaseModel):
    source_instance_id: str
    page_id: str
    name: str
    slug: str
    version_num: int
    version_id: str = ""
    nas_path: str = Field(default="", exclude=True)
    snapshot_dir: str = Field(default="", exclude=True)
    asset_hashes: list[str] = Field(default_factory=list)
    content_digest: str = ""


class AssemblyElementLocator(BaseModel, extra="forbid"):
    pf_id: str | None = None
    selector: str | None = None
    text: str | None = None
    component_name: str | None = None

    @model_validator(mode="after")
    def check_locator(self):
        if not any(v and v.strip() for v in (self.pf_id, self.selector, self.text, self.component_name)):
            raise ValueError("An element locator is required")
        return self


class AssemblyTargetRef(BaseModel):
    source_instance_id: str
    locator: AssemblyElementLocator | None = None


class AssemblyConnection(BaseModel):
    source: AssemblyTargetRef
    target: AssemblyTargetRef
    description: str


class AssemblySharedState(BaseModel):
    key: str
    initial_value: Any = None
    description: str = ""


class AssemblyPlanPayload(BaseModel):
    title: str
    entry: str
    summary: str = ""
    connections: list[AssemblyConnection] = Field(default_factory=list)
    shared_state: list[AssemblySharedState] = Field(default_factory=list)


class AssemblyFlowTrigger(AssemblyElementLocator):
    event: Literal["click", "submit", "change"] = "click"
    policy: Literal["claim", "observe"] = "claim"


class AssemblyStateCondition(BaseModel, extra="forbid"):
    state_key: str = Field(min_length=1)
    equals: Any = None
    not_equals: Any = None


class AssemblyNavigate(BaseModel, extra="forbid"):
    type: Literal["navigate"]
    target: str


class AssemblyBack(BaseModel, extra="forbid"):
    type: Literal["back"]


class AssemblyOpenOverlay(BaseModel, extra="forbid"):
    type: Literal["openOverlay"]
    target: str
    backdrop: bool = True


class AssemblyCloseOverlay(BaseModel, extra="forbid"):
    type: Literal["closeOverlay"]
    target: str | None = None


class AssemblySetState(BaseModel, extra="forbid"):
    type: Literal["setState"]
    key: str = Field(min_length=1)
    value: Any


class AssemblyPatchTarget(BaseModel, extra="forbid"):
    type: Literal["patchTarget"]
    target: str
    locator: AssemblyElementLocator
    text: str | None = None
    value: str | None = None
    visible: bool | None = None
    add_class: str | None = None
    remove_class: str | None = None

    @model_validator(mode="after")
    def check_patch(self):
        if all(v is None for v in (self.text, self.value, self.visible, self.add_class, self.remove_class)):
            raise ValueError("Empty patch")
        return self


AssemblyFlowAction = Annotated[
    AssemblyNavigate | AssemblyBack | AssemblyOpenOverlay | AssemblyCloseOverlay | AssemblySetState | AssemblyPatchTarget,
    Field(discriminator="type"),
]


class AssemblyFlowTransition(BaseModel, extra="forbid", populate_by_name=True):
    id: str = Field(min_length=1)
    from_source: str = Field(alias="from")
    trigger: AssemblyFlowTrigger
    when: AssemblyStateCondition | None = None
    actions: list[AssemblyFlowAction] = Field(min_length=1)


class AssemblyFlowSpec(BaseModel, extra="forbid"):
    schema_version: Literal[1] = 1
    title: str = Field(min_length=1)
    entry: str
    initial_state: dict[str, Any] = Field(default_factory=dict)
    transitions: list[AssemblyFlowTransition]


def validate_flow_spec_against_snapshots(spec: AssemblyFlowSpec, snapshots: list[dict]) -> AssemblyFlowSpec:
    """Resolve all frame references before emitting executable host markup."""
    ids = {s["source_instance_id"] for s in snapshots}
    if len(ids) != len(snapshots) or any(not re.fullmatch(r"[\w-]+", key) for key in ids):
        raise ValueError("Invalid or duplicate source_instance_id")
    if len({t.id for t in spec.transitions}) != len(spec.transitions):
        raise ValueError("Duplicate transition id")
    refs = {spec.entry}
    for transition in spec.transitions:
        refs.add(transition.from_source)
        for action in transition.actions:
            target = getattr(action, "target", None)
            if target is not None:
                refs.add(target)
    if refs - ids:
        raise ValueError(f"Unknown source_instance_id: {sorted(refs - ids)}")
    return spec
