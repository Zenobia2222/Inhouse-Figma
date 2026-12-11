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
  gen_extra_prompt: string
  dc_gateway_base_url: string
  dc_extra_prompt: string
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
  harness?: HarnessSettings
  harness_defaults?: HarnessSettings
  dc_default_guidance_prompt?: string
  dc_contract_prompt?: string
  gen_default_rules_prompt?: string
  gen_contract_prompt?: string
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

export type ShellTheme =
  | 'geist-light'
  | 'figma-light'
  | 'carbon-warm'
  | 'clinical-dark'
  | 'linear-dark'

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
  engine_type: string
  locked_model: string
  task_timeout_sec: number
  max_concurrent_runs: number
  asr_configured: boolean
  require_byok: boolean
}

export interface ViewportSpec {
  id: 'fluid' | 'desktop' | 'widescreen' | 'tablet' | 'mobile'
  label: string
  width: number
  height: number
}

export const VIEWPORT_PRESETS: ViewportSpec[] = [
  { id: 'fluid', label: '自适应窗口 100%', width: 1440, height: 900 },
  { id: 'desktop', label: '桌面 1440×900', width: 1440, height: 900 },
  { id: 'widescreen', label: '宽屏 1920×1080', width: 1920, height: 1080 },
  { id: 'tablet', label: '平板 768×1024', width: 768, height: 1024 },
  { id: 'mobile', label: '手机 390×844', width: 390, height: 844 },
]

export type PageType = 'screen' | 'flow'

export interface ProjectPage {
  id: string
  project_id: string
  name: string
  slug: string
  page_type: PageType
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
  has_external_assets: boolean
  created_at: string
}

export interface ImportHtmlOut {
  project: Project
  page?: ProjectPage | null
  version: ProjectVersion
  warnings: string[]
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
}

export interface SelectedCanvasTarget {
  pf_id: string
  component_name: string
  tag: string
  width: number
  height: number
  x: number
  y: number
  text_preview: string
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
}

export interface AttachedElementSnapshot {
  element_id: string
  source?: 'shared' | 'private_crop' | 'canvas_target'
  name: string
  category: string
  description: string
  image_hash: string
  image_url: string
  auto_matched?: boolean
  appearance_desc?: string | null
  effect_desc?: string | null
  interaction_desc?: string | null
  base_width?: number | null
  base_height?: number | null
  bbox_rel?: BBoxRel | null
}

export type RunStatus = 'running' | 'success' | 'failed' | 'timeout' | 'cancelled'

export interface RunItem {
  id: string
  project_id: string
  page_id?: string | null
  user_ldap: string
  prompt: string
  element_ids: string[]
  attached_elements: AttachedElementSnapshot[]
  source_page_ids?: string[]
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

export type SfsSource = 'latest' | 'version' | 'html' | 'folder'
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
  status: SfsRunStatus
  markdown?: string | null
  warnings?: string[]
  error_message_safe: string | null
}


export interface SketchArtboardSummary {
  id: string
  name: string
  page_name: string
  width: number
  height: number
  layer_count: number
  text_count: number
  bitmap_count: number
  spec_chars: number
}

export interface SketchStatusOut {
  imported: boolean
  filename?: string | null
  imported_at?: string | null
  asset_count: number
  artboards: SketchArtboardSummary[]
}

export interface SketchDraftPromptOut {
  prompt: string
  artboard_name: string
  used_reference_image: boolean
  model_id: string
  latency_ms: number
  warnings: string[]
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
