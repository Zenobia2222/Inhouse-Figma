/**
 * Shared frontend domain types aligned with backend Pydantic schemas.
 *
 * Sections:
 *  - Auth & Harness / User Settings
 *  - Projects, Pages & Versions
 *  - Shared Elements & Project Reference Designs
 *  - Runs & SSE Trace Events
 *  - Deconstruct, MasterGo & Design Library
 *  - Visual Edit & Canvas Controls
 */

export interface UserInfo {
  ldap_username: string
  display_name: string
  auth_mode: string
}

export interface HarnessSettings {
  gen_max_output_tokens: number
  gen_timeout_seconds: number
  gen_allowed_tools: string
  gen_file_layout: 'four_files' | 'single_file'
  gen_early_stop: boolean
  gen_thinking_tokens: number
  gen_small_model: string
  gen_v0_rsi_max_rounds?: number
  gen_v0_rsi_target_score?: number
  gen_extra_prompt: string
  dc_gateway_base_url: string
  dc_extra_prompt: string
  sfs_skill?: 'v12' | 'zh'
  sfs_extra_prompt?: string
}

export interface HarnessCapabilities {
  supports_vision: boolean
  supports_tools: boolean
  supports_structured_output: boolean
  supports_reasoning_effort: boolean
  supports_resume: boolean
}

export interface EffectiveSettings {
  explicit_model: string | null
  effective_model: string
  default_model: string
  explicit_deconstruct_model?: string | null
  effective_deconstruct_model?: string | null
  default_deconstruct_model?: string | null
  capabilities: HarnessCapabilities
}

export interface UserApiKeyStatus {
  configured: boolean
  masked_key: string | null
  locked_model: string
  preferred_model?: string | null
  deconstruct_model?: string | null
  gateway_base_url?: string | null
  effective_gateway_base_url?: string
  deconstruct_key_masked?: string | null
  mastergo_token_configured?: boolean
  mastergo_token_masked?: string | null
  harness?: HarnessSettings
  harness_defaults?: HarnessSettings
  effective_settings?: EffectiveSettings | null
  capabilities?: HarnessCapabilities | null
  runner_engine?: string | null
  codex_frozen_prompt_contract?: string | null
  dc_default_guidance_prompt?: string
  dc_contract_prompt?: string
  gen_default_rules_prompt?: string
  gen_contract_prompt?: string
  sfs_default_rules_prompt?: string
  sfs_contract_prompt?: string
  engine_type: string
  updated_at: string | null
}

export interface UserSettingsUpdate {
  api_key?: string
  preferred_model?: string
  deconstruct_model?: string
  gateway_base_url?: string
  deconstruct_api_key?: string
  clear_deconstruct_key?: boolean
  mastergo_token?: string
  clear_mastergo_token?: boolean
  harness?: Partial<HarnessSettings>
  reset_harness?: boolean
}

export interface ModelProbeOut {
  ok: boolean
  models: string[]
  latency_ms: number
  protocol: string
  message: string
}

export type ShellTheme = 'light' | 'dark'

export type ShellLayout =
  | 'floating-figma'
  | 'split-v0'
  | 'clinical-console'
  | 'editorial-tabs'

export type TraceStyle = 'summary-pill' | 'stepper' | 'log-table' | 'grouped'

export interface ExperimentProfile {
  id: string
  name: string
  tagline: string
  theme_hint: string
  has_plugin: boolean
}

export interface RuntimeConfig {
  codex_cli_available?: boolean
  chromium_available?: boolean
  engine_type: string
  locked_model: string
  task_timeout_sec: number
  max_concurrent_runs: number
  asr_configured: boolean
  require_byok: boolean
}

export type WorkspaceMode = 'define' | 'edit' | 'present'

export interface ViewportSpec {
  id: 'widescreen'
  label: string
  width: number
  height: number
}

export const VIEWPORT_PRESETS: ViewportSpec[] = [
  { id: 'widescreen', label: '1920×1200', width: 1920, height: 1200 },
]

export type PageType = 'screen' | 'flow'

export interface ProjectPage {
  id: string
  project_id: string
  name: string
  slug: string
  page_type: PageType
  origin_kind?: 'manual' | 'assembly'
  sort_order: number
  session_id: string | null
  current_version: number
  baseline_version: number
  pending_revert_note: string | null
  is_running: boolean
  active_run_id: string | null
  created_at: string
  updated_at: string
}

export interface Project {
  id: string
  owner_ldap: string
  name: string
  session_id: string | null
  current_version: number
  baseline_version: number
  pending_revert_note: string | null
  is_running: boolean
  active_run_id: string | null
  pages: ProjectPage[]
  created_at: string
  updated_at: string
}

export interface ProjectVersion {
  id: string
  project_id: string
  page_id?: string | null
  version_num: number
  parent_version: number
  referenced_hashes: string[]
  run_id: string | null
  prompt_summary: string
  commit_message?: string
  suggested_commit_message?: string
  has_external_assets: boolean
  created_at: string
}

export interface ImportHtmlOut {
  project: Project
  page?: ProjectPage | null
  version: ProjectVersion
  warnings: string[]
}

export interface DeletePageVersionOut {
  deleted_version_num: number
  page: ProjectPage
  versions: ProjectVersion[]
}

export type VisualRoleTarget = 'texture' | 'button' | 'textbox'

export interface PageControlItem {
  pf_id: string
  constraints?: string
  role: 'button' | 'textbox'
  label: string
  outer_html?: string
  data_action?: string
  logic?: string
}

export interface VisualPatchOp {
  pf_id: string
  component_name?: string
  dx?: number
  dy?: number
  width?: number
  height?: number
  text?: string
  reorder_delta?: number
  role_target?: VisualRoleTarget
}

export interface SelectedCanvasTarget {
  pf_id: string
  constraints?: string
  logic?: string
  component_name: string
  tag: string
  role?: VisualRoleTarget
  width: number
  height: number
  x: number
  y: number
  text_preview: string
  outer_html?: string
  data_action?: string
}

export type ElementKind = 'control' | 'texture'

export interface SharedPlacement {
  appearance_desc?: string
  effect_desc?: string
  instance_id: string
  element_id: string
  element_kind: ElementKind
  bbox_rel: BBoxRel
}

export interface SharedElement {
  id: string
  name: string
  category: string
  purpose?: string
  behavior?: string
  appearance_desc?: string | null
  effect_desc?: string | null
  interaction_desc?: string | null
  base_width?: number | null
  base_height?: number | null
  element_kind?: ElementKind | null
  description: string
  image_hash: string
  image_url: string
  file_ext?: string
  creator_ldap: string
  can_edit: boolean
  version: number
  is_preset: boolean
  created_at: string
  updated_at: string
}

export interface ElementUploadOut {
  image_hash: string
  image_url: string
  width: number
  height: number
  size_bytes: number
}

export type CardType = 'thinking' | 'read' | 'edit' | 'validate'
export type CardStatus = 'running' | 'success' | 'error'

export interface StandardTraceEvent {
  rsi_stage?: string | null
  run_id: string
  seq: number
  card_type: CardType
  status: CardStatus
  title: string
  detail: string
  duration_ms: number
  timestamp: string
}

export interface BBoxRel {
  x_pct: number
  y_pct: number
  w_pct: number
  h_pct: number
}

export interface CropRect {
  x: number
  y: number
  w: number
  h: number
}

export interface DeconstructImageOut {
  raw_hash: string
  source_hash: string
  width: number
  height: number
  image_url: string
  size_bytes: number
}

export interface DeconstructItem {
  temp_id: string
  name: string
  category: string
  rect: CropRect
  appearance_desc: string
  effect_desc: string
  interaction_desc: string
  base_width: number
  base_height: number
  matched_element_id?: string | null
  match_confidence?: 'high' | 'medium' | null
  match_reason?: string | null
  element_kind?: ElementKind
  matched_element_kind?: ElementKind | null
}

export interface DeconstructExtractOut {
  source_hash: string
  width: number
  height: number
  items: DeconstructItem[]
  model: string
  latency_ms: number
  repaired: boolean
  warnings: string[]
}

export type DeconstructJobStatus = 'running' | 'success' | 'failed' | 'cancelled'

export interface DeconstructJobOut {
  id: string
  project_id: string
  owner_ldap: string
  source_hash: string
  status: DeconstructJobStatus
  model: string
  last_seq: number
  result?: DeconstructExtractOut | null
  error_code?: string | null
  error_message?: string | null
  created_at: string
  started_at: string
  finished_at?: string | null
}

export interface DeconstructJobTraceEvent {
  job_id: string
  seq: number
  card_type: 'thread' | 'turn' | 'item' | 'error' | 'progress' | 'done' | string
  status: 'started' | 'completed' | 'failed' | 'running' | 'success' | 'cancelled' | string
  duration_ms?: number
  error_code?: string | null
  error_message?: string | null
}

export interface DeconstructJobDoneEvent {
  job_id: string
  seq?: number
  card_type?: 'done'
  status: 'success' | 'failed' | 'cancelled'
  error_code?: string | null
  error_message?: string | null
}

export interface CroppedAssetOut {
  temp_id: string
  crop_hash: string
  image_url: string
  name: string
  category: string
  appearance_desc: string
  effect_desc: string
  interaction_desc: string
  base_width: number
  base_height: number
  width: number
  height: number
  bbox_rel: BBoxRel
  element_kind?: ElementKind
}

export interface DeconstructCropOut {
  source_hash: string
  crops: CroppedAssetOut[]
}

export interface PrivateAssetIn {
  crop_hash: string
  name: string
  category: string
  appearance_desc: string
  effect_desc: string
  interaction_desc: string
  base_width?: number
  base_height?: number
  bbox_rel?: BBoxRel
  element_kind?: ElementKind
}

export interface AttachedElementSnapshot {
  viewport_width?: number | null
  viewport_height?: number | null
  instance_id?: string | null
  element_id: string
  source?: 'shared' | 'private_crop' | 'canvas_target' | 'reference_design'
  name: string
  category: string
  description: string
  image_hash: string
  image_url: string
  auto_matched?: boolean
  design_asset_id?: string | null
  design_version_id?: string | null
  design_version_num?: number | null
  design_name?: string | null
  version_label?: string | null
  latest_version_num?: number | null
  appearance_desc?: string | null
  effect_desc?: string | null
  interaction_desc?: string | null
  base_width?: number | null
  base_height?: number | null
  bbox_rel?: BBoxRel | null
  element_kind?: ElementKind
}

export type RunStatus = 'running' | 'success' | 'failed' | 'timeout' | 'cancelled'

export interface RunItem {
  id: string
  project_id: string
  page_id?: string | null
  user_ldap: string
  prompt: string
  mode?: 'auto' | 'revise' | 'create' | 'redesign'
  element_ids: string[]
  attached_elements: AttachedElementSnapshot[]
  source_page_ids?: string[]
  mastergo_bundle_id?: string | null
  baseline_version: number
  result_version: number | null
  status: RunStatus
  error_code?: string | null
  error_message_safe: string | null
  events: StandardTraceEvent[]
  created_at: string
  finished_at: string | null
}

export interface RunDonePayload {
  run_id: string
  status: RunStatus
  result_version: number | null
  error_message_safe: string | null
}

export type SfsSource = 'latest' | 'version' | 'html' | 'folder' | 'selection'
export type SfsRunStatus = 'running' | 'success' | 'failed' | 'cancelled'

export interface SfsRunItem {
  id: string
  project_id: string
  page_id?: string | null
  source: SfsSource
  version_num: number | null
  include_session: boolean
  instruction: string
  status: SfsRunStatus
  markdown: string | null
  facts: Record<string, unknown> | null
  manifest: Record<string, unknown> | null
  warnings: string[]
  events: StandardTraceEvent[]
  error_message_safe: string | null
  created_at: string
  finished_at: string | null
}

export interface SfsDonePayload {
  run_id: string
  source?: SfsSource
  status: SfsRunStatus
  markdown?: string | null
  warnings?: string[]
  error_message_safe: string | null
}

export interface SfsSkillMeta {
  skill_id: string
  name: string
  description: string
  is_default: boolean
  bytes: number
  updated_at: string
}

export type HtmlReproLevel = 'self-contained' | 'partial' | 'interactive-dependent' | 'invalid'

export interface HtmlReproCheck {
  entry_found: boolean
  missing_refs: string[]
  external_refs: string[]
  fetch_calls: string[]
  host_api_refs: string[]
  level: HtmlReproLevel
  notes: string[]
}

export interface HtmlFileEntry {
  path: string
  size: number
  sha256: string
}

export interface HtmlPackageManifest {
  input_kind: 'single-file' | 'folder'
  entry: string
  files: HtmlFileEntry[]
  total_bytes: number
  package_sha256: string
  repro: HtmlReproCheck
}

export interface HtmlVersionImportOut {
  version_num: number
  label: string
  manifest: HtmlPackageManifest
}

export interface HtmlStateStep {
  action: string
  target_key: string
}

export interface HtmlStateSnapshot {
  state_id: string
  version_id: string
  name: string
  parent_state_id: string | null
  steps: HtmlStateStep[]
  screenshot_ref: string | null
  screen_signature?: string | null
}

export interface HtmlElementObject {
  object_id: string
  version_id: string
  state_id: string
  state_element_key: string
  label: string
  semantic: Record<string, string>
  bbox: [number, number, number, number] | null
}

export interface HtmlRelation {
  from_object_id: string
  to_object_id: string
  kind: 'triggers' | 'navigates_to' | 'saves_to' | 'same_business_entity'
  note: string
}

export interface HtmlStateGraph {
  version_id: string
  states: HtmlStateSnapshot[]
  objects: HtmlElementObject[]
  relations: HtmlRelation[]
}

export interface HtmlStateIn {
  state_id: string
  name: string
  parent_state_id?: string | null
  steps?: HtmlStateStep[]
  screen_signature?: string | null
}

export interface HtmlElementIn {
  object_id: string
  state_id: string
  state_element_key: string
  label: string
  semantic?: Record<string, string>
  bbox?: number[] | null
}

export interface HtmlRelationIn {
  from_object_id: string
  to_object_id: string
  kind: HtmlRelation['kind']
  note?: string
}

export interface SfsDraftOut {
  doc_id: string
  version_id: string
  scope_object_ids: string[]
  title: string
  body_md: string
  decisions: Array<Record<string, unknown>>
}

export interface SfsDraftIn {
  doc_id: string
  scope_object_ids?: string[]
  title: string
  body_md?: string
  decisions?: Array<Record<string, unknown>>
}

export interface SfsSnapshotRef {
  number: number
  sha256: string
}

export interface HtmlAddStateOut {
  state_id: string
  graph: HtmlStateGraph
}

export interface SfsSnapshotRecord {
  number: number
  sha256: string
  draft: SfsDraftOut
}

export type HtmlPhaseStatus = 'pending' | 'running' | 'done' | 'waiting_decision' | 'failed'

export interface HtmlAnalysisPhase {
  name: string
  status: HtmlPhaseStatus
  detail: string
}

export interface HtmlAnalysisDecision {
  decision_id: string
  kind: string
  question: string
  options: string[]
  answer: string | null
  note: string
}

export interface HtmlAnalysisEvent {
  seq: number
  phase: string
  message: string
}

export interface HtmlAnalysisSnapshot {
  job_id: string
  version_id: string
  cancelled: boolean
  phases: HtmlAnalysisPhase[]
  decisions: HtmlAnalysisDecision[]
  findings: Record<string, string[]>
  candidates: Array<{ key: string; label: string; action: string }>
  events: HtmlAnalysisEvent[]
  pending_decision_ids: string[]
}

export interface ProjectDesign {
  id: string
  project_id: string
  page_id?: string | null
  name: string
  image_hash: string
  width: number
  height: number
  sort_order: number
  image_url: string
  created_at: string
}

export type MasterGoBundleState =
  | 'QUEUED'
  | 'FETCHING'
  | 'LOCALIZING'
  | 'READY'
  | 'GENERATING'
  | 'CONSUMED'
  | 'FAILED'
  | 'CANCELLED'
  | 'EXPIRED'
  | 'CLEANED'

export interface MasterGoLayerItem {
  id: string
  name: string
  type: string
  width: number
  height: number
}

export interface MasterGoPagesOut {
  file_id: string
  page_id: string | null
  resolved_layer_id: string | null
  layers: MasterGoLayerItem[]
}

export interface MasterGoBundleOut {
  id: string
  project_id: string
  page_id: string
  state: MasterGoBundleState
  file_id: string
  page_node_id: string | null
  layer_id: string
  frame_name: string
  canvas_width: number
  canvas_height: number
  reference_image_hash: string | null
  reference_source: 'none' | 'mcp_render' | 'user_upload'
  section_count: number
  asset_count: number
  png_count: number
  svg_count: number
  missing_fonts: string[]
  degraded_warnings: string[]
  prefill_prompt: string
  manifest_digest: string | null
  error_code: string | null
  error_message: string | null
  expires_at: string | null
  created_at: string
  updated_at: string
}

// Phase 6: Team Shared Design Library
export interface DesignLibraryProject {
  id: string
  name: string
  description: string
  creator_ldap: string
  can_delete: boolean
  sort_order: number
  folder_count: number
  asset_count: number
  created_at: string
  updated_at: string
}

export interface DesignLibraryFolder {
  id: string
  library_project_id: string
  name: string
  creator_ldap: string
  can_delete: boolean
  sort_order: number
  asset_count: number
  created_at: string
  updated_at: string
}

export interface DesignAssetVersion {
  id: string
  asset_id: string
  version_num: number
  version_label: string
  note: string
  image_hash: string
  image_url: string
  thumb_url: string
  width: number
  height: number
  file_size: number
  uploader_ldap: string
  mastergo_url?: string | null
  is_latest: boolean
  can_delete: boolean
  created_at: string
}

export interface DesignAsset {
  id: string
  library_project_id: string
  library_project_name: string
  folder_id: string | null
  folder_name: string
  name: string
  creator_ldap: string
  can_delete: boolean
  version_count: number
  latest_version_num: number
  latest_version: DesignAssetVersion | null
  created_at: string
  updated_at: string
}

export interface DesignAssetDetail extends DesignAsset {
  versions: DesignAssetVersion[]
}

export interface ReferenceDesignInput {
  source: 'library' | 'temp'
  image_hash: string
  design_version_id?: string | null
  name?: string | null
}

export interface AttachedReferenceDesign {
  key: string
  source: 'library' | 'temp'
  image_hash: string
  image_url: string
  name: string
  width: number
  height: number
  design_asset_id?: string | null
  design_version_id?: string | null
  design_version_num?: number | null
  version_label?: string | null
  is_latest?: boolean
  latest_version_num?: number | null
  // Per-reference deconstruction bindings (cascade-cleaned when this reference is removed)
  privateAssets?: CroppedAssetOut[]
  sharedElements?: SharedElement[]
  sharedPlacements?: SharedPlacement[]
}

export interface ReferenceUploadOut {
  image_hash: string
  image_url: string
  width: number
  height: number
  file_size: number
  name: string
}

// --- Assembly Workbench v2 (Zero-Loss Multi-Frame Host) ---
export interface AssemblyElementLocator {
  pf_id?: string | null
  selector?: string | null
  text?: string | null
  component_name?: string | null
}

export interface AssemblyTargetRef {
  source_instance_id: string
  locator?: AssemblyElementLocator | null
}

export interface AssemblyConnection {
  source: AssemblyTargetRef
  target: AssemblyTargetRef
  description: string
}

export interface AssemblySharedState {
  key: string
  initial_value?: unknown
  description: string
}

export interface AssemblyPlanPayload {
  title: string
  entry: string
  summary: string
  connections: AssemblyConnection[]
  shared_state: AssemblySharedState[]
}

export interface AssemblySourceSnapshot {
  source_instance_id: string
  page_id: string
  name: string
  slug: string
  version_num: number
  version_id: string
  asset_hashes: string[]
  content_digest: string
  upstream_changed?: boolean
}

export interface AssemblyAvailableSource {
  page_id: string
  name: string
  slug: string
  origin_kind: 'manual' | 'assembly'
  version_id: string
  version_num: number
}

export interface AssemblyPlanOut extends AssemblyPlanPayload {
  id: string
  session_id: string
  status: 'ready' | 'stale' | 'superseded' | 'confirmed'
  revision: number
  plan_hash: string
  target_page_id: string | null
  run_id: string | null
}

export interface AssemblyPickedRef {
  source_instance_id: string
  page_id: string
  page_name: string
  version_num: number
  pf_id: string
  component_name: string
  text_hint?: string
  role?: string
}

export interface AssemblyMessageOut {
  id: string
  seq: number
  role: 'user' | 'assistant'
  content: string
  status: 'running' | 'completed' | 'failed'
  plan_id: string | null
  references: AssemblyPickedRef[]
  tool_trace: string[]
}

export interface AssemblySessionOut {
  id: string
  project_id: string
  workbench_page_id: string
  revision: number
  status: 'draft' | 'discussing' | 'plan_ready' | 'stale' | 'confirmed' | 'archived'
  active_turn_id: string | null
  source_snapshots: AssemblySourceSnapshot[]
}

export interface AssemblyWorkbenchResponse {
  session: AssemblySessionOut
  messages: AssemblyMessageOut[]
  latest_plan: AssemblyPlanOut | null
  available_sources: AssemblyAvailableSource[]
}

export interface AssemblyConfirmOut {
  page_id: string
  run_id: string
  plan_id: string
  already_confirmed: boolean
}

export interface AssemblyStreamEvent {
  seq: number
  type:
    | 'turn.started'
    | 'tool.call'
    | 'assistant.delta'
    | 'assistant.completed'
    | 'plan.proposed'
    | 'plan.invalidated'
    | 'turn.failed'
    | 'turn.completed'
  turn_id?: string
  name?: string
  delta?: string
  content?: string
  plan_id?: string
  revision?: number
  plan?: AssemblyPlanPayload
}
