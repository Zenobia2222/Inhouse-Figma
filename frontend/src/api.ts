/**
 * Backend HTTP & SSE API client.
 *
 * Endpoints grouped by domain:
 *  - Auth, User Keys & Harness Settings
 *  - Projects, Pages, Versions & Visual Patches
 *  - Runs & SSE Event Streams
 *  - Elements, Deconstruct, MasterGo, Design Library & HTML Studio
 */

import type { RequirementRule, RequirementSection } from './utils/interactionRequirements'
import type {
  AssemblyConfirmOut,
  AssemblyMessageOut,
  AssemblyPickedRef,
  AssemblyPlanOut,
  AssemblyStreamEvent,
  AssemblyWorkbenchResponse,
  DeconstructCropOut,
  DeconstructExtractOut,
  DeconstructImageOut,
  DeconstructItem,
  DeconstructJobDoneEvent,
  DeconstructJobOut,
  DeconstructJobTraceEvent,
  DeletePageVersionOut,
  DesignAsset,
  DesignAssetDetail,
  DesignAssetVersion,
  DesignLibraryFolder,
  DesignLibraryProject,
  ElementUploadOut,
  ExperimentProfile,
  HtmlElementIn,
  HtmlElementObject,
  HtmlPackageManifest,
  HtmlRelation,
  HtmlRelationIn,
  HtmlStateGraph,
  HtmlAddStateOut,
  HtmlStateIn,
  HtmlVersionImportOut,
  ImportHtmlOut,
  MasterGoBundleOut,
  MasterGoPagesOut,
  ModelProbeOut,
  PrivateAssetIn,
  SharedPlacement,
  Project,
  ProjectDesign,
  ProjectPage,
  ProjectVersion,
  ReferenceDesignInput,
  ReferenceUploadOut,
  RunDonePayload,
  RunItem,
  RuntimeConfig,
  SelectedCanvasTarget,
  SharedElement,
  StandardTraceEvent,
  SfsRunItem,
  SfsDonePayload,
  SfsSkillMeta,
  SfsDraftIn,
  SfsDraftOut,
  SfsSnapshotRecord,
  HtmlAnalysisSnapshot,
  SfsSnapshotRef,
  UserApiKeyStatus,
  UserInfo,
  UserSettingsUpdate,
  VisualPatchOp,
} from './types'

interface SfsRunInput {
  source: SfsRunItem['source']
  version_num?: number
  include_session: boolean
  instruction: string
  files?: File[]
  targets?: SelectedCanvasTarget[]
  skill_override?: 'v12' | 'zh'
}

function submitSfsRun(path: string, { files, ...input }: SfsRunInput) {
  if (!files?.length) {
    return request<SfsRunItem>(path, { method: 'POST', body: JSON.stringify(input) })
  }
  const body = new FormData()
  body.append('source', input.source)
  body.append('include_session', String(input.include_session))
  body.append('instruction', input.instruction)
  if (input.skill_override) body.append('skill_override', input.skill_override)
  files.forEach((file) => body.append('files', file, file.webkitRelativePath || file.name))
  return request<SfsRunItem>(path, { method: 'POST', body })
}

export class ApiError extends Error {
  status: number
  detail?: unknown
  constructor(message: string, status: number, detail?: unknown) {
    super(message)
    this.status = status
    this.detail = detail
  }
}

function formatApiErrorDetail(detail: unknown): string {
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    const messages = detail.map((item) => {
      if (typeof item === 'string') return item
      if (item && typeof item === 'object') {
        const record = item as Record<string, unknown>
        if (typeof record.msg === 'string') return record.msg
        if (typeof record.message === 'string') return record.message
      }
      return '请求参数校验失败'
    }).filter(Boolean)
    if (messages.length) return messages.join('；')
  }
  if (detail && typeof detail === 'object') {
    const record = detail as Record<string, unknown>
    if (typeof record.message === 'string') return record.message
    if (typeof record.msg === 'string') return record.msg
  }
  return ''
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = {
    ...(init.headers as Record<string, string> | undefined),
  }
  if (!(init.body instanceof FormData) && init.body !== undefined) {
    headers['Content-Type'] = 'application/json'
  }

  const res = await fetch(path, {
    ...init,
    credentials: 'include',
    headers,
  })

  if (!res.ok) {
    let msg = `请求失败 (${res.status})`
    let rawDetail: unknown = undefined
    try {
      const data = await res.json()
      rawDetail = data?.detail
      const detail = formatApiErrorDetail(data?.detail)
      if (detail) msg = detail
    } catch {
      const txt = await res.text().catch(() => '')
      if (txt) msg = txt.slice(0, 200)
    }
    throw new ApiError(msg, res.status, rawDetail)
  }

  const ct = res.headers.get('content-type') || ''
  if (ct.includes('application/json')) {
    return (await res.json()) as T
  }
  return (await res.text()) as unknown as T
}

export const api = {
  organizeRequirements: (pageId: string, rules: RequirementRule[], instruction: string, signal: AbortSignal) =>
    request<RequirementSection[]>(`/api/pages/${pageId}/interaction-sections`, {
      method: 'POST', body: JSON.stringify({ rules, instruction }), signal,
    }),
  // Auth
  login: (username: string, password: string) =>
    request<UserInfo>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ username, password }),
    }),
  logout: () => request<{ ok: boolean }>('/api/auth/logout', { method: 'POST' }),
  me: () => request<UserInfo>('/api/auth/me'),

  // V2 Per-User BYOK & Runtime Config (US-11)
  getUserApiKey: () => request<UserApiKeyStatus>('/api/user/api-key'),
  saveUserApiKey: (payload: UserSettingsUpdate) =>
    request<UserApiKeyStatus>('/api/user/api-key', {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  probeModels: (payload: {
    target: 'generation' | 'deconstruct'
    api_key?: string
    gateway_base_url?: string
    model?: string
    protocol?: 'auto' | 'openai' | 'responses'
  }) =>
    request<ModelProbeOut>('/api/user/models/probe', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  deleteUserApiKey: () => request<{ ok: boolean }>('/api/user/api-key', { method: 'DELETE' }),
  getRuntimeConfig: () => request<RuntimeConfig>('/api/config/runtime'),
  listProfiles: () => request<ExperimentProfile[]>('/api/profiles'),

  // V2 Intranet ASR Voice Transcription (US-10)
  transcribeVoice: (wavBlob: Blob) => {
    const fd = new FormData()
    fd.append('audio', wavBlob, 'voice.wav')
    return request<{ text: string }>('/api/asr/transcribe', {
      method: 'POST',
      body: fd,
    })
  },

  // Projects
  listProjects: () => request<Project[]>('/api/projects'),
  createProject: (name: string) =>
    request<Project>('/api/projects', {
      method: 'POST',
      body: JSON.stringify({ name }),
    }),
  getProject: (id: string) => request<Project>(`/api/projects/${id}`),
  renameProject: (id: string, name: string) =>
    request<Project>(`/api/projects/${id}`, {
      method: 'PATCH',
      body: JSON.stringify({ name }),
    }),
  deleteProject: (id: string) =>
    request<{ ok: boolean }>(`/api/projects/${id}`, { method: 'DELETE' }),

  // Phase 4 v2.0: Pages (Project 1:N Page) & Page-scoped REST APIs
  listPages: (projectId: string) => request<ProjectPage[]>(`/api/projects/${projectId}/pages`),
  createPage: (projectId: string, name: string) =>
    request<ProjectPage>(`/api/projects/${projectId}/pages`, {
      method: 'POST',
      body: JSON.stringify({ name }),
    }),
  renamePage: (pageId: string, name: string) =>
    request<ProjectPage>(`/api/pages/${pageId}`, {
      method: 'PATCH',
      body: JSON.stringify({ name }),
    }),
  deletePage: (pageId: string) =>
    request<{ ok: boolean }>(`/api/pages/${pageId}`, { method: 'DELETE' }),
  importPageHtml: (pageId: string, filename: string, html: string) =>
    request<ImportHtmlOut>(`/api/pages/${pageId}/import-html`, {
      method: 'POST',
      body: JSON.stringify({ filename, html }),
    }),
  listPageDesigns: (pageId: string) => request<ProjectDesign[]>(`/api/pages/${pageId}/designs`),
  uploadPageDesigns: async (pageId: string, files: File[]): Promise<ProjectDesign[]> => {
    const fd = new FormData()
    files.forEach((f) => fd.append('files', f))
    return request<ProjectDesign[]>(`/api/pages/${pageId}/designs`, {
      method: 'POST',
      body: fd,
    })
  },
  renamePageDesign: (pageId: string, designId: string, name: string) =>
    request<ProjectDesign>(`/api/pages/${pageId}/designs/${designId}`, {
      method: 'PATCH',
      body: JSON.stringify({ name }),
    }),
  deletePageDesign: (pageId: string, designId: string) =>
    request<{ ok: boolean }>(`/api/pages/${pageId}/designs/${designId}`, {
      method: 'DELETE',
    }),
  createPageSfsRun: (pageId: string, input: SfsRunInput) =>
    submitSfsRun(`/api/pages/${pageId}/sfs-runs`, input),
  listPageRuns: (pageId: string) => request<RunItem[]>(`/api/pages/${pageId}/runs`),
  createPageRun: (
    pageId: string,
    prompt: string,
    element_ids: string[],
    opts?: {
      mode?: 'auto' | 'revise' | 'create' | 'redesign'
      viewport_width?: number
      viewport_height?: number
      base_version?: number
      auto_match_elements?: boolean
      profile_id?: string
      private_assets?: PrivateAssetIn[]
      shared_placements?: SharedPlacement[]
      reference_image_hash?: string | null
      reference_designs?: ReferenceDesignInput[]
      source_page_ids?: string[]
      target_components?: SelectedCanvasTarget[]
      mastergo_bundle_id?: string | null
    },
  ) =>
    request<RunItem>(`/api/pages/${pageId}/runs`, {
      method: 'POST',
      body: JSON.stringify({
        prompt,
        element_ids,
        private_assets: opts?.private_assets ?? [],
        shared_placements: opts?.shared_placements ?? [],
        reference_image_hash: opts?.reference_image_hash ?? null,
        reference_designs: opts?.reference_designs ?? [],
        source_page_ids: opts?.source_page_ids ?? [],
        target_components: opts?.target_components ?? [],
        base_version: opts?.base_version,
        auto_match_elements: opts?.auto_match_elements ?? true,
        ...(opts?.profile_id ? { profile_id: opts.profile_id } : {}),
        mode: opts?.mode ?? 'auto',
        viewport_width: opts?.viewport_width ?? 1920,
        viewport_height: opts?.viewport_height ?? 1200,
        ...(opts?.mastergo_bundle_id ? { mastergo_bundle_id: opts.mastergo_bundle_id } : {}),
      }),
    }),

  // Phase 5: MasterGo MCP Direct Import
  listMasterGoPages: (projectId: string, url: string) =>
    request<MasterGoPagesOut>(`/api/projects/${projectId}/mastergo/pages`, {
      method: 'POST',
      body: JSON.stringify({ url }),
    }),
  startMasterGoImport: (
    projectId: string,
    payload: {
      url: string
      page_id: string
      layer_id?: string
      optional_reference_image_hash?: string
    },
  ) =>
    request<MasterGoBundleOut>(`/api/projects/${projectId}/mastergo/import`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  getMasterGoBundle: (projectId: string, bundleId: string) =>
    request<MasterGoBundleOut>(`/api/projects/${projectId}/mastergo/bundles/${bundleId}`),
  cancelMasterGoBundle: (projectId: string, bundleId: string) =>
    request<MasterGoBundleOut>(`/api/projects/${projectId}/mastergo/bundles/${bundleId}/cancel`, {
      method: 'POST',
    }),
  getLatestPageMasterGoBundle: (pageId: string) =>
    request<MasterGoBundleOut | null>(`/api/pages/${pageId}/mastergo/latest-bundle`),

  // Phase 6: Team Shared Design Library
  listDesignLibraryProjects: () =>
    request<DesignLibraryProject[]>('/api/design-library/projects'),
  createDesignLibraryProject: (payload: { name: string; description?: string; sort_order?: number }) =>
    request<DesignLibraryProject>('/api/design-library/projects', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updateDesignLibraryProject: (id: string, payload: { name?: string; description?: string; sort_order?: number }) =>
    request<DesignLibraryProject>(`/api/design-library/projects/${id}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  deleteDesignLibraryProject: (id: string) =>
    request<{ ok: boolean }>(`/api/design-library/projects/${id}`, { method: 'DELETE' }),
  listDesignLibraryFolders: (projectId: string) =>
    request<DesignLibraryFolder[]>(`/api/design-library/projects/${projectId}/folders`),
  createDesignLibraryFolder: (projectId: string, payload: { name: string; sort_order?: number }) =>
    request<DesignLibraryFolder>(`/api/design-library/projects/${projectId}/folders`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updateDesignLibraryFolder: (folderId: string, payload: { name?: string; sort_order?: number }) =>
    request<DesignLibraryFolder>(`/api/design-library/folders/${folderId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  deleteDesignLibraryFolder: (folderId: string, moveAssetsToUncategorized = false) =>
    request<{ ok: boolean; moved_to_uncategorized?: number }>(
      `/api/design-library/folders/${folderId}?move_assets_to_uncategorized=${moveAssetsToUncategorized ? 'true' : 'false'}`,
      { method: 'DELETE' },
    ),
  listDesignAssets: (params?: {
    project_id?: string
    folder_id?: string
    uncategorized?: boolean
    q?: string
    scope?: 'all' | 'mine' | 'week'
  }) => {
    const qs = new URLSearchParams()
    if (params?.project_id) qs.set('project_id', params.project_id)
    if (params?.uncategorized) qs.set('uncategorized', 'true')
    else if (params?.folder_id) qs.set('folder_id', params.folder_id)
    if (params?.q) qs.set('q', params.q)
    if (params?.scope) qs.set('scope', params.scope)
    const s = qs.toString()
    return request<DesignAsset[]>(`/api/design-library/assets${s ? `?${s}` : ''}`)
  },
  getDesignAssetDetail: (assetId: string) =>
    request<DesignAssetDetail>(`/api/design-library/assets/${assetId}`),
  createDesignAsset: (fd: FormData) =>
    request<DesignAssetDetail>('/api/design-library/assets', { method: 'POST', body: fd }),
  updateDesignAsset: (assetId: string, payload: { name?: string; folder_id?: string | null }) =>
    request<DesignAsset>(`/api/design-library/assets/${assetId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  deleteDesignAsset: (assetId: string) =>
    request<{ ok: boolean }>(`/api/design-library/assets/${assetId}`, { method: 'DELETE' }),
  appendDesignAssetVersion: (assetId: string, fd: FormData) =>
    request<DesignAssetVersion>(`/api/design-library/assets/${assetId}/versions`, {
      method: 'POST',
      body: fd,
    }),
  deleteDesignAssetVersion: (versionId: string) =>
    request<{ ok: boolean }>(`/api/design-library/versions/${versionId}`, { method: 'DELETE' }),
  uploadTempReference: (projectId: string, file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return request<ReferenceUploadOut>(`/api/projects/${projectId}/references/upload`, {
      method: 'POST',
      body: fd,
    })
  },
  listPageVersions: (pageId: string) =>
    request<ProjectVersion[]>(`/api/pages/${pageId}/versions`),
  updatePageVersionCommitMessage: (pageId: string, versionNum: number, commitMessage: string) =>
    request<ProjectVersion>(`/api/pages/${pageId}/versions/${versionNum}/commit-message`, {
      method: 'PATCH',
      body: JSON.stringify({ commit_message: commitMessage }),
    }),
  deletePageVersion: (pageId: string, versionNum: number) =>
    request<DeletePageVersionOut>(
      `/api/pages/${pageId}/versions/${versionNum}`,
      { method: 'DELETE' },
    ),
  updateProjectVersionCommitMessage: (projectId: string, versionNum: number, commitMessage: string) =>
    request<ProjectVersion>(`/api/projects/${projectId}/versions/${versionNum}/commit-message`, {
      method: 'PATCH',
      body: JSON.stringify({ commit_message: commitMessage }),
    }),
  getPageVersionPreviewHtml: (pageId: string, versionNum: number) =>
    request<string>(`/api/pages/${pageId}/versions/${versionNum}/preview`),
  applyPageVisualPatch: (pageId: string, versionNum: number, patches: VisualPatchOp[], summary?: string) =>
    request<ImportHtmlOut>(`/api/pages/${pageId}/versions/${versionNum}/visual-patch`, {
      method: 'POST',
      body: JSON.stringify({ patches, summary: summary || '' }),
    }),
  setPageBaseline: (pageId: string, versionNum: number) =>
    request<ProjectPage>(`/api/pages/${pageId}/baseline`, {
      method: 'POST',
      body: JSON.stringify({ version_num: versionNum }),
    }),
  getPageExportUrl: (pageId: string, versionNum: number) =>
    `/api/pages/${pageId}/versions/${versionNum}/export`,
  importHtml: (projectId: string, filename: string, html: string) =>
    request<ImportHtmlOut>(`/api/projects/${projectId}/import-html`, {
      method: 'POST',
      body: JSON.stringify({ filename, html }),
    }),
  listProjectDesigns: (projectId: string) =>
    request<ProjectDesign[]>(`/api/projects/${projectId}/designs`),
  uploadProjectDesigns: async (projectId: string, files: File[]): Promise<ProjectDesign[]> => {
    const fd = new FormData()
    files.forEach((f) => fd.append('files', f))
    return request<ProjectDesign[]>(`/api/projects/${projectId}/designs`, {
      method: 'POST',
      body: fd,
    })
  },
  renameProjectDesign: (projectId: string, designId: string, name: string) =>
    request<ProjectDesign>(`/api/projects/${projectId}/designs/${designId}`, {
      method: 'PATCH',
      body: JSON.stringify({ name }),
    }),
  deleteProjectDesign: (projectId: string, designId: string) =>
    request<{ ok: boolean }>(`/api/projects/${projectId}/designs/${designId}`, {
      method: 'DELETE',
    }),

  // Shared Elements
  listElements: (q?: string, category?: string) => {
    const params = new URLSearchParams()
    if (q) params.set('q', q)
    if (category && category !== '全部') params.set('category', category)
    const qs = params.toString()
    return request<SharedElement[]>(`/api/elements${qs ? `?${qs}` : ''}`)
  },
  uploadElementImage: (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return request<ElementUploadOut>('/api/elements/upload', {
      method: 'POST',
      body: fd,
    })
  },
  createElement: (payload: {
    name: string
    category: string
    description: string
    image_hash: string
    appearance_desc?: string
    effect_desc?: string
    interaction_desc?: string
    base_width?: number | null
    base_height?: number | null
    element_kind?: 'control' | 'texture' | null
  }) =>
    request<SharedElement>('/api/elements', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updateElement: (
    id: string,
    payload: {
      name?: string
      category?: string
      description?: string
      image_hash?: string
      appearance_desc?: string
      effect_desc?: string
      interaction_desc?: string
      base_width?: number | null
      base_height?: number | null
      element_kind?: 'control' | 'texture' | null
    },
  ) =>
    request<SharedElement>(`/api/elements/${id}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  deleteElement: (id: string) =>
    request<{ ok: boolean }>(`/api/elements/${id}`, { method: 'DELETE' }),

  // Phase 2.0: Design Draft Element Deconstruction
  uploadDeconstructImage: (projectId: string, file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return request<DeconstructImageOut>(`/api/projects/${projectId}/deconstruct/image`, {
      method: 'POST',
      body: fd,
    })
  },
  extractDeconstructItems: (projectId: string, sourceHash: string, signal?: AbortSignal) =>
    request<DeconstructExtractOut>(`/api/projects/${projectId}/deconstruct/extract`, {
      method: 'POST',
      body: JSON.stringify({ source_hash: sourceHash }),
      signal,
    }),
  createDeconstructJob: (projectId: string, sourceHash: string) =>
    request<DeconstructJobOut>(`/api/projects/${projectId}/deconstruct/jobs`, {
      method: 'POST',
      body: JSON.stringify({ source_hash: sourceHash }),
    }),
  getDeconstructJob: (projectId: string, jobId: string) =>
    request<DeconstructJobOut>(
      `/api/projects/${projectId}/deconstruct/jobs/${encodeURIComponent(jobId)}`,
    ),
  cancelDeconstructJob: (projectId: string, jobId: string) =>
    request<DeconstructJobOut>(
      `/api/projects/${projectId}/deconstruct/jobs/${encodeURIComponent(jobId)}/cancel`,
      { method: 'POST' },
    ),
  subscribeDeconstructJobStream: (
    projectId: string,
    jobId: string,
    callbacks: {
      afterSeq?: number
      onTrace: (event: DeconstructJobTraceEvent) => void
      onDone: (payload: DeconstructJobDoneEvent) => void
      onConnectionChange?: (state: 'connected' | 'reconnecting') => void
      onHeartbeat?: () => void
    },
  ): (() => void) => {
    let closed = false
    let lastSeq = callbacks.afterSeq ?? 0
    let es: EventSource | null = null
    let retryTimer: number | null = null
    let watchdog: number | undefined
    const reconnect = () => {
      if (closed || retryTimer !== null) return
      window.clearTimeout(watchdog)
      es?.close()
      callbacks.onConnectionChange?.('reconnecting')
      retryTimer = window.setTimeout(connect, 1500)
    }
    const received = () => {
      window.clearTimeout(watchdog)
      watchdog = window.setTimeout(reconnect, 30000)
      callbacks.onConnectionChange?.('connected')
      callbacks.onHeartbeat?.()
    }
    const connect = () => {
      if (closed) return
      retryTimer = null
      watchdog = window.setTimeout(reconnect, 30000)
      const url = `/api/projects/${encodeURIComponent(projectId)}/deconstruct/jobs/${encodeURIComponent(jobId)}/stream?afterSeq=${lastSeq}`
      es = new EventSource(url, { withCredentials: true })
      es.addEventListener('ping', received)
      es.addEventListener('trace', (event) => {
        try {
          const parsed = JSON.parse((event as MessageEvent).data) as DeconstructJobTraceEvent
          if (parsed.job_id !== jobId || parsed.seq <= lastSeq) return
          received()
          lastSeq = parsed.seq
          callbacks.onTrace(parsed)
        } catch { /* ignore malformed trace */ }
      })
      es.addEventListener('done', (event) => {
        closed = true
        window.clearTimeout(watchdog)
        es?.close()
        try {
          callbacks.onDone(JSON.parse((event as MessageEvent).data) as DeconstructJobDoneEvent)
        } catch {
          callbacks.onDone({
            job_id: jobId,
            status: 'failed',
            error_code: 'STREAM_PARSE_ERROR',
            error_message: '事件流已结束',
          })
        }
      })
      es.addEventListener('error', (event) => {
        const rawData = (event as MessageEvent).data
        if (typeof rawData === 'string' && rawData.length > 0) {
          closed = true
          window.clearTimeout(watchdog)
          es?.close()
          try {
            const parsed = JSON.parse(rawData) as { error_code?: string; error_message?: string }
            callbacks.onDone({
              job_id: jobId,
              status: 'failed',
              error_code: parsed.error_code ?? 'JOB_INTERRUPTED',
              error_message: parsed.error_message ?? '拆解任务异常中断，请重试',
            })
          } catch {
            callbacks.onDone({
              job_id: jobId,
              status: 'failed',
              error_code: 'JOB_INTERRUPTED',
              error_message: '拆解任务异常中断，请重试',
            })
          }
          return
        }
        reconnect()
      })
    }
    connect()
    return () => {
      closed = true
      window.clearTimeout(watchdog)
      if (retryTimer !== null) window.clearTimeout(retryTimer)
      es?.close()
    }
  },
  cropDeconstructItems: (projectId: string, sourceHash: string, items: DeconstructItem[]) =>
    request<DeconstructCropOut>(`/api/projects/${projectId}/deconstruct/crop`, {
      method: 'POST',
      body: JSON.stringify({ source_hash: sourceHash, items }),
    }),
  promoteDeconstructCrop: (
    projectId: string,
    payload: {
      crop_hash: string
      name: string
      category: string
      appearance_desc: string
      effect_desc: string
      interaction_desc: string
      base_width?: number
      base_height?: number
      element_kind?: 'control' | 'texture'
    },
  ) =>
    request<SharedElement>(`/api/projects/${projectId}/deconstruct/promote`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  finalizeDeconstructKinds: (
    projectId: string,
    items: Array<{ element_id: string; element_kind: 'control' | 'texture' }>,
  ) =>
    request<{ ok: boolean; finalized_ids: string[] }>(
      `/api/projects/${projectId}/deconstruct/finalize-kinds`,
      {
        method: 'POST',
        body: JSON.stringify({ items }),
      },
    ),

  // SFS Reverse Specification
  createSfsRun: (projectId: string, input: SfsRunInput) =>
    submitSfsRun(`/api/projects/${projectId}/sfs-runs`, input),
  getSfsRun: (runId: string) => request<SfsRunItem>(`/api/sfs-runs/${runId}`),

  // SFS Skill online viewing & editing
  listSfsSkills: () =>
    request<SfsSkillMeta[]>(`/api/sfs-skills`, { method: 'GET' }),
  getSfsSkill: (skillId: string) =>
    request<SfsSkillMeta & { content: string }>(`/api/sfs-skills/${skillId}`, { method: 'GET' }),
  saveSfsSkill: (skillId: string, content: string) =>
    request<SfsSkillMeta & { content: string }>(`/api/sfs-skills/${skillId}`, {
      method: 'PUT',
      body: JSON.stringify({ content }),
    }),
  subscribeSfsRunStream: (runId: string, callbacks: {
    onTrace: (event: StandardTraceEvent) => void
    onDone: (payload: SfsDonePayload) => void
    onConnectionChange?: (state: 'connected' | 'reconnecting') => void
    onHeartbeat?: () => void
  }): (() => void) => {
    let closed = false
    let lastSeq = 0
    let es: EventSource | null = null
    let retryTimer: number | null = null
    let watchdog: number | undefined
    const reconnect = () => {
      if (closed || retryTimer !== null) return
      window.clearTimeout(watchdog)
      es?.close()
      callbacks.onConnectionChange?.('reconnecting')
      retryTimer = window.setTimeout(connect, 1500)
    }
    const received = () => {
      window.clearTimeout(watchdog)
      watchdog = window.setTimeout(reconnect, 30000)
      callbacks.onConnectionChange?.('connected')
      callbacks.onHeartbeat?.()
    }
    const connect = () => {
      if (closed) return
      retryTimer = null
      watchdog = window.setTimeout(reconnect, 30000)
      es = new EventSource(`/api/sfs-runs/${encodeURIComponent(runId)}/stream?afterSeq=${lastSeq}`, { withCredentials: true })
      es.addEventListener('ping', received)
      es.addEventListener('trace', (event) => {
        try {
          const parsed = JSON.parse((event as MessageEvent).data) as StandardTraceEvent
          if (parsed.run_id !== runId || parsed.seq <= lastSeq) return
          received()
          lastSeq = parsed.seq
          callbacks.onTrace(parsed)
        } catch { /* ignore malformed trace */ }
      })
      es.addEventListener('done', (event) => {
        closed = true
        window.clearTimeout(watchdog)
        es?.close()
        try {
          callbacks.onDone(JSON.parse((event as MessageEvent).data) as SfsDonePayload)
        } catch {
          callbacks.onDone({ run_id: runId, status: 'failed', markdown: null, warnings: [], error_message_safe: '事件流已结束' })
        }
      })
      es.onerror = reconnect
    }
    connect()
    return () => {
      closed = true
      window.clearTimeout(watchdog)
      if (retryTimer !== null) window.clearTimeout(retryTimer)
      es?.close()
    }
  },

  listRuns: (projectId: string) => request<RunItem[]>(`/api/projects/${projectId}/runs`),
  createRun: (
    projectId: string,
    prompt: string,
    element_ids: string[],
    opts?: {
      mode?: 'auto' | 'revise' | 'create' | 'redesign'
      viewport_width?: number
      viewport_height?: number
      base_version?: number
      auto_match_elements?: boolean
      profile_id?: string
      private_assets?: PrivateAssetIn[]
      shared_placements?: SharedPlacement[]
      reference_image_hash?: string | null
      target_components?: SelectedCanvasTarget[]
    },
  ) =>
    request<RunItem>(`/api/projects/${projectId}/runs`, {
      method: 'POST',
      body: JSON.stringify({
        prompt,
        element_ids,
        private_assets: opts?.private_assets ?? [],
        shared_placements: opts?.shared_placements ?? [],
        reference_image_hash: opts?.reference_image_hash ?? null,
        target_components: opts?.target_components ?? [],
        base_version: opts?.base_version,
        auto_match_elements: opts?.auto_match_elements ?? true,
        ...(opts?.profile_id ? { profile_id: opts.profile_id } : {}),
        mode: opts?.mode ?? 'auto',
        viewport_width: opts?.viewport_width ?? 1920,
        viewport_height: opts?.viewport_height ?? 1200,
      }),
    }),
  retryRun: (runId: string, exclude_element_ids: string[] = []) =>
    request<RunItem>(`/api/runs/${runId}/retry`, {
      method: 'POST',
      body: JSON.stringify({ exclude_element_ids }),
    }),
  cancelRun: (runId: string) =>
    request<{ ok: boolean; cancelled: boolean }>(`/api/runs/${runId}/cancel`, {
      method: 'POST',
    }),


  // Versions & Preview & Baseline & Export
  listVersions: (projectId: string) =>
    request<ProjectVersion[]>(`/api/projects/${projectId}/versions`),
  getVersionPreviewHtml: (projectId: string, versionNum: number) =>
    request<string>(`/api/projects/${projectId}/versions/${versionNum}/preview`),
  applyVisualPatch: (projectId: string, versionNum: number, patches: VisualPatchOp[], summary?: string) =>
    request<ImportHtmlOut>(`/api/projects/${projectId}/versions/${versionNum}/visual-patch`, {
      method: 'POST',
      body: JSON.stringify({ patches, summary: summary || '' }),
    }),
  setBaseline: (projectId: string, versionNum: number) =>
    request<Project>(`/api/projects/${projectId}/baseline`, {
      method: 'POST',
      body: JSON.stringify({ version_num: versionNum }),
    }),
  getExportUrl: (projectId: string, versionNum: number) =>
    `/api/projects/${projectId}/versions/${versionNum}/export`,
  getErrorReportUrl: (runId: string) => `/api/runs/${runId}/error-report`,
  importHtmlVersion: (pageId: string, body: { source_dir: string; entry: string; label?: string }) =>
    request<HtmlVersionImportOut>(`/api/pages/${pageId}/html-versions`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  uploadHtmlVersion: (pageId: string, files: Array<{ file: File; path: string }>, entry: string) => {
    const form = new FormData()
    form.append('entry', entry)
    for (const item of files) form.append('files', item.file, item.path)
    return request<HtmlVersionImportOut>(`/api/pages/${pageId}/html-versions/upload`, {
      method: 'POST',
      body: form,
    })
  },
  getHtmlManifest: (pageId: string, versionNum: number) =>
    request<HtmlPackageManifest>(`/api/pages/${pageId}/html-versions/${versionNum}/manifest`),
  htmlVersionFileUrl: (pageId: string, versionNum: number, file: string) =>
    `/api/pages/${pageId}/html-versions/${versionNum}/files/${file.split('/').map(encodeURIComponent).join('/')}`,
  getHtmlStates: (pageId: string, versionNum: number) =>
    request<HtmlStateGraph>(`/api/pages/${pageId}/html-versions/${versionNum}/states`),
  addHtmlState: (pageId: string, versionNum: number, body: HtmlStateIn) =>
    request<HtmlAddStateOut>(`/api/pages/${pageId}/html-versions/${versionNum}/states`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  lockHtmlElement: (pageId: string, versionNum: number, body: HtmlElementIn) =>
    request<HtmlElementObject>(`/api/pages/${pageId}/html-versions/${versionNum}/elements`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  relateHtmlElements: (pageId: string, versionNum: number, body: HtmlRelationIn) =>
    request<HtmlRelation>(`/api/pages/${pageId}/html-versions/${versionNum}/relations`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  saveSfsDraft: (pageId: string, versionNum: number, body: SfsDraftIn) =>
    request<SfsDraftOut>(`/api/pages/${pageId}/html-versions/${versionNum}/sfs/draft`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  getSfsDraft: (pageId: string, versionNum: number, docId: string) =>
    request<SfsDraftOut>(`/api/pages/${pageId}/html-versions/${versionNum}/sfs/${encodeURIComponent(docId)}/draft`),
  createSfsSnapshot: (pageId: string, versionNum: number, docId: string) =>
    request<SfsSnapshotRef>(
      `/api/pages/${pageId}/html-versions/${versionNum}/sfs/${encodeURIComponent(docId)}/snapshots`,
      { method: 'POST' },
    ),
  startHtmlAnalysis: (pageId: string, versionNum: number) =>
    request<HtmlAnalysisSnapshot & { job_id: string }>(
      `/api/pages/${pageId}/html-versions/${versionNum}/analysis`,
      { method: 'POST' },
    ),
  pollHtmlAnalysis: (pageId: string, versionNum: number, jobId: string, afterSeq = 0) =>
    request<HtmlAnalysisSnapshot>(
      `/api/pages/${pageId}/html-versions/${versionNum}/analysis/${jobId}?after_seq=${afterSeq}`,
    ),
  reportHtmlCandidates: (
    pageId: string,
    versionNum: number,
    jobId: string,
    candidates: Array<{ key: string; label: string; action: string }>,
  ) =>
    request<HtmlAnalysisSnapshot>(
      `/api/pages/${pageId}/html-versions/${versionNum}/analysis/${jobId}/candidates`,
      { method: 'PUT', body: JSON.stringify({ candidates }) },
    ),
  answerHtmlDecision: (pageId: string, versionNum: number, jobId: string, decisionId: string, answer: string) =>
    request<HtmlAnalysisSnapshot>(
      `/api/pages/${pageId}/html-versions/${versionNum}/analysis/${jobId}/decisions/${encodeURIComponent(decisionId)}`,
      { method: 'POST', body: JSON.stringify({ answer }) },
    ),
  buildSfsSkeleton: (pageId: string, versionNum: number, scopeObjectIds: string[]) =>
    request<{ markdown: string }>(
      `/api/pages/${pageId}/html-versions/${versionNum}/sfs/skeleton`,
      { method: 'POST', body: JSON.stringify({ scope_object_ids: scopeObjectIds }) },
    ),
  getSfsSnapshot: (pageId: string, versionNum: number, docId: string, number: number) =>
    request<SfsSnapshotRecord>(
      `/api/pages/${pageId}/html-versions/${versionNum}/sfs/${encodeURIComponent(docId)}/snapshots/${number}`,
    ),
  listSfsSnapshots: (pageId: string, versionNum: number, docId: string) =>
    request<SfsSnapshotRef[]>(
      `/api/pages/${pageId}/html-versions/${versionNum}/sfs/${encodeURIComponent(docId)}/snapshots`,
    ),

  // Assembly Workbench v2 (Multi-turn read-only discussion + frozen snapshots + atomic confirm)
  getActiveAssemblySession: (projectId: string) =>
    request<AssemblyWorkbenchResponse>(`/api/projects/${encodeURIComponent(projectId)}/assembly-sessions/active`),
  createAssemblySession: (projectId: string, source_page_ids: string[] = []) =>
    request<AssemblyWorkbenchResponse>(`/api/projects/${encodeURIComponent(projectId)}/assembly-sessions`, {
      method: 'POST',
      body: JSON.stringify({ source_page_ids }),
    }),
  updateAssemblySources: (sessionId: string, source_page_ids: string[]) =>
    request<AssemblyWorkbenchResponse>(`/api/assembly-sessions/${encodeURIComponent(sessionId)}/sources`, {
      method: 'PUT',
      body: JSON.stringify({ source_page_ids }),
    }),
  getAssemblyFrozenPreviewHtml: (sessionId: string, sourceInstanceId: string) =>
    request<string>(
      `/api/assembly-sessions/${encodeURIComponent(sessionId)}/sources/${encodeURIComponent(sourceInstanceId)}/preview`,
    ),
  sendAssemblyMessage: (
    sessionId: string,
    content: string,
    references: AssemblyPickedRef[] = [],
  ) =>
    request<{
      turn_id: string
      session_id: string
      user_message: AssemblyMessageOut
      assistant_message: AssemblyMessageOut
    }>(`/api/assembly-sessions/${encodeURIComponent(sessionId)}/messages`, {
      method: 'POST',
      body: JSON.stringify({ content, references }),
    }),
  renameAssemblyPlan: (planId: string, title: string, expectedRevision: number) =>
    request<AssemblyPlanOut>(`/api/assembly-plans/${encodeURIComponent(planId)}`, {
      method: 'PATCH',
      body: JSON.stringify({ title, expected_revision: expectedRevision }),
    }),
  confirmAssemblyPlan: (
    planId: string,
    payload: { expected_revision: number; idempotency_key: string; page_name?: string },
  ) =>
    request<AssemblyConfirmOut>(`/api/assembly-plans/${encodeURIComponent(planId)}/confirm`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
}

/**
 * Resilient SSE subscriber supporting gapless `afterSeq` replay across refreshes and reconnects.
 */
export function subscribeRunStream(
  runId: string,
  initialAfterSeq: number,
  callbacks: {
    onTrace: (ev: StandardTraceEvent) => void
    onDone: (payload: RunDonePayload) => void
    onConnectionChange?: (state: 'connected' | 'reconnecting') => void
  },
): () => void {
  let closed = false
  let lastSeq = initialAfterSeq
  let es: EventSource | null = null
  let retryTimer: number | null = null

  const connect = () => {
    if (closed) return
    const url = `/api/runs/${encodeURIComponent(runId)}/stream?afterSeq=${lastSeq}`
    es = new EventSource(url, { withCredentials: true })

    es.onopen = () => {
      callbacks.onConnectionChange?.('connected')
    }

    es.addEventListener('trace', (e) => {
      try {
        const parsed = JSON.parse((e as MessageEvent).data) as StandardTraceEvent
        if (parsed.seq > lastSeq) {
          lastSeq = parsed.seq
        }
        callbacks.onTrace(parsed)
      } catch {
        // ignore malformed chunk
      }
    })

    es.addEventListener('done', (e) => {
      closed = true
      es?.close()
      try {
        const parsed = JSON.parse((e as MessageEvent).data) as RunDonePayload
        callbacks.onDone(parsed)
      } catch {
        callbacks.onDone({
          run_id: runId,
          status: 'failed',
          result_version: null,
          error_message_safe: '事件流已结束',
        })
      }
    })

    es.onerror = () => {
      es?.close()
      if (closed) return
      callbacks.onConnectionChange?.('reconnecting')
      retryTimer = window.setTimeout(connect, 1500)
    }
  }

  connect()

  return () => {
    closed = true
    if (retryTimer !== null) window.clearTimeout(retryTimer)
    es?.close()
  }
}

/**
 * Resilient SSE subscriber for Assembly Workbench v2 discussion turns.
 */
export function subscribeAssemblyStream(
  sessionId: string,
  initialAfterSeq: number,
  callbacks: {
    onEvent: (ev: AssemblyStreamEvent) => void
    onConnectionChange?: (state: 'connected' | 'reconnecting') => void
  },
): () => void {
  let closed = false
  let lastSeq = initialAfterSeq
  let es: EventSource | null = null
  let retryTimer: number | null = null

  const handleMessage = (eventType: AssemblyStreamEvent['type']) => (e: Event) => {
    try {
      const parsed = JSON.parse((e as MessageEvent).data) as Partial<AssemblyStreamEvent>
      const seq = typeof parsed.seq === 'number' ? parsed.seq : 0
      if (seq > 0 && seq <= lastSeq) return
      if (seq > lastSeq) lastSeq = seq
      callbacks.onEvent({
        ...parsed,
        seq,
        type: eventType,
      })
    } catch {
      // ignore malformed chunk
    }
  }

  const connect = () => {
    if (closed) return
    const url = `/api/assembly-sessions/${encodeURIComponent(sessionId)}/stream?after_seq=${lastSeq}`
    es = new EventSource(url, { withCredentials: true })

    es.onopen = () => {
      callbacks.onConnectionChange?.('connected')
    }

    const eventTypes: AssemblyStreamEvent['type'][] = [
      'turn.started',
      'tool.call',
      'assistant.delta',
      'assistant.completed',
      'plan.proposed',
      'plan.invalidated',
      'turn.failed',
      'turn.completed',
    ]
    for (const type of eventTypes) {
      es.addEventListener(type, handleMessage(type))
    }

    es.onerror = () => {
      es?.close()
      if (closed) return
      callbacks.onConnectionChange?.('reconnecting')
      retryTimer = window.setTimeout(connect, 1500)
    }
  }

  connect()

  return () => {
    closed = true
    if (retryTimer !== null) window.clearTimeout(retryTimer)
    es?.close()
  }
}
