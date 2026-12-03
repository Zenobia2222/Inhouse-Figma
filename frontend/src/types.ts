export interface UserInfo {
  ldap_username: string
  display_name: string
  auth_mode: string
}

export type EngineType = 'dsh_gateway' | 'dsh_cli' | 'cc_cli'
export type ApiProtocol = 'chat-completions' | 'responses' | 'anthropic-messages'

export interface ModelConfig {
  engine_type: EngineType
  protocol: ApiProtocol
  model_name: string
  gateway_base_url: string
  supports_vision: boolean
  max_tokens: number
  timeout_seconds: number
  temperature: string | null
  api_key_configured: boolean
  updated_by: string
  updated_at: string
}

export interface ModelGatewayTestOut {
  ok: boolean
  latency_ms: number
  message: string
  models: string[]
}

export interface UserApiKeyStatus {
  configured: boolean
  masked_key: string | null
  locked_model: string
  engine_type: string
  updated_at: string | null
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
  created_at: string
  updated_at: string
}

export interface ProjectVersion {
  id: string
  project_id: string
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
  version: ProjectVersion
  warnings: string[]
}

export interface SharedElement {
  id: string
  name: string
  category: string
  purpose?: string
  behavior?: string
  description: string
  image_hash: string
  image_url: string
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

export interface AttachedElementSnapshot {
  element_id: string
  name: string
  category: string
  description: string
  image_hash: string
  image_url: string
  auto_matched?: boolean
}

export type RunStatus = 'running' | 'success' | 'failed' | 'timeout' | 'cancelled'

export interface RunItem {
  id: string
  project_id: string
  user_ldap: string
  prompt: string
  element_ids: string[]
  attached_elements: AttachedElementSnapshot[]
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
