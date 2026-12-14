import type {
  CroppedAssetOut,
  DeconstructCropOut,
  DeconstructExtractOut,
  DeconstructImageOut,
  DeconstructItem,
  ElementUploadOut,
  ExperimentProfile,
  ImportHtmlOut,
  ModelProbeOut,
  PrivateAssetIn,
  Project,
  ProjectDesign,
  ProjectPage,
  ProjectVersion,
  RunDonePayload,
  RunItem,
  RuntimeConfig,
  SelectedCanvasTarget,
  SharedElement,
  SketchDraftPromptOut,
  SketchStatusOut,
  StandardTraceEvent,
  SfsRunItem,
  SfsDonePayload,
  UserApiKeyStatus,
  UserInfo,
  UserSettingsUpdate,
  VisualPatchOp,
} from './types'

export class ApiError extends Error {
  status: number
  constructor(message: string, status: number) {
    super(message)
    this.status = status
  }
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
    try {
      const data = await res.json()
      if (data?.detail) msg = String(data.detail)
    } catch {
      const txt = await res.text().catch(() => '')
      if (txt) msg = txt.slice(0, 200)
    }
    throw new ApiError(msg, res.status)
  }

  const ct = res.headers.get('content-type') || ''
  if (ct.includes('application/json')) {
    return (await res.json()) as T
  }
  return (await res.text()) as unknown as T
}

export const api = {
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
    protocol?: 'auto' | 'anthropic' | 'openai'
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
  createPageSfsRun: (
    pageId: string,
    payload: {
      source: SfsRunItem['source']
      version_num?: number
      include_session: boolean
      instruction: string
      files?: File[]
    },
  ) => {
    const files = payload.files
    if (files?.length) {
      const fd = new FormData()
      fd.append('source', payload.source)
      if (payload.version_num !== undefined) fd.append('version_num', String(payload.version_num))
      fd.append('include_session', String(payload.include_session))
      fd.append('instruction', payload.instruction)
      files.forEach((file) => fd.append('files', file, file.webkitRelativePath || file.name))
      return request<SfsRunItem>(`/api/pages/${pageId}/sfs-runs`, { method: 'POST', body: fd })
    }
    return request<SfsRunItem>(`/api/pages/${pageId}/sfs-runs`, {
      method: 'POST',
      body: JSON.stringify({
        source: payload.source,
        version_num: payload.version_num,
        include_session: payload.include_session,
        instruction: payload.instruction,
      }),
    })
  },
  listPageRuns: (pageId: string) => request<RunItem[]>(`/api/pages/${pageId}/runs`),
  createPageRun: (
    pageId: string,
    prompt: string,
    element_ids: string[],
    opts?: {
      mode?: 'auto' | 'revise' | 'create'
      viewport_width?: number
      viewport_height?: number
      base_version?: number
      auto_match_elements?: boolean
      profile_id?: string
      private_assets?: PrivateAssetIn[]
      reference_image_hash?: string | null
      reference_image_hashes?: string[]
      source_page_ids?: string[]
      target_components?: SelectedCanvasTarget[]
    },
  ) =>
    request<RunItem>(`/api/pages/${pageId}/runs`, {
      method: 'POST',
      body: JSON.stringify({
        prompt,
        element_ids,
        private_assets: opts?.private_assets ?? [],
        reference_image_hash: opts?.reference_image_hash ?? null,
        reference_image_hashes: opts?.reference_image_hashes ?? [],
        source_page_ids: opts?.source_page_ids ?? [],
        target_components: opts?.target_components ?? [],
        base_version: opts?.base_version,
        auto_match_elements: opts?.auto_match_elements ?? true,
        profile_id: opts?.profile_id ?? 'clinical-dark',
        mode: opts?.mode ?? 'auto',
        viewport_width: opts?.viewport_width ?? 1440,
        viewport_height: opts?.viewport_height ?? 900,
      }),
    }),
  listPageVersions: (pageId: string) =>
    request<ProjectVersion[]>(`/api/pages/${pageId}/versions`),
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
  getProjectSketch: (projectId: string) =>
    request<SketchStatusOut>(`/api/projects/${projectId}/sketch`),
  importProjectSketch: async (projectId: string, file: File): Promise<SketchStatusOut> => {
    const fd = new FormData()
    fd.append('file', file)
    return request<SketchStatusOut>(`/api/projects/${projectId}/sketch/import`, {
      method: 'POST',
      body: fd,
    })
  },
  compileProjectSketch: (projectId: string, artboardId: string) =>
    request<ImportHtmlOut>(`/api/projects/${projectId}/sketch/compile`, {
      method: 'POST',
      body: JSON.stringify({ artboard_id: artboardId }),
    }),
  draftSketchPrompt: (
    projectId: string,
    artboardId: string,
    referenceImageHash?: string | null,
    userHint?: string | null,
  ) =>
    request<SketchDraftPromptOut>(`/api/projects/${projectId}/sketch/draft-prompt`, {
      method: 'POST',
      body: JSON.stringify({
        artboard_id: artboardId,
        reference_image_hash: referenceImageHash ?? null,
        user_hint: userHint ?? null,
      }),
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
    },
  ) =>
    request<SharedElement>(`/api/projects/${projectId}/deconstruct/promote`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  // SFS Reverse Specification
  createSfsRun: (
    projectId: string,
    payload: {
      source: SfsRunItem['source']
      version_num?: number
      include_session: boolean
      instruction: string
      files?: File[]
    },
  ) => {
    const files = payload.files
    if (files?.length) {
      const fd = new FormData()
      fd.append('source', payload.source)
      if (payload.version_num !== undefined) fd.append('version_num', String(payload.version_num))
      fd.append('include_session', String(payload.include_session))
      fd.append('instruction', payload.instruction)
      files.forEach((file) => fd.append('files', file, file.webkitRelativePath || file.name))
      return request<SfsRunItem>(`/api/projects/${projectId}/sfs-runs`, { method: 'POST', body: fd })
    }
    return request<SfsRunItem>(`/api/projects/${projectId}/sfs-runs`, {
      method: 'POST',
      body: JSON.stringify({
        source: payload.source,
        version_num: payload.version_num,
        include_session: payload.include_session,
        instruction: payload.instruction,
      }),
    })
  },
  getSfsRun: (runId: string) => request<SfsRunItem>(`/api/sfs-runs/${runId}`),
  subscribeSfsRunStream: (runId: string, callbacks: {
    onTrace: (event: StandardTraceEvent) => void
    onDone: (payload: SfsDonePayload) => void
    onConnectionChange?: (state: 'connected' | 'reconnecting') => void
  }): (() => void) => {
    let closed = false
    let lastSeq = 0
    let es: EventSource | null = null
    let retryTimer: number | null = null
    const connect = () => {
      if (closed) return
      es = new EventSource(`/api/sfs-runs/${encodeURIComponent(runId)}/stream?afterSeq=${lastSeq}`, { withCredentials: true })
      es.onopen = () => callbacks.onConnectionChange?.('connected')
      es.addEventListener('trace', (event) => {
        try {
          const parsed = JSON.parse((event as MessageEvent).data) as StandardTraceEvent
          lastSeq = Math.max(lastSeq, parsed.seq)
          callbacks.onTrace(parsed)
        } catch { /* ignore malformed trace */ }
      })
      es.addEventListener('done', (event) => {
        closed = true
        es?.close()
        try {
          callbacks.onDone(JSON.parse((event as MessageEvent).data) as SfsDonePayload)
        } catch {
          callbacks.onDone({ run_id: runId, status: 'failed', markdown: null, warnings: [], error_message_safe: '事件流已结束' })
        }
      })
      es.onerror = () => {
        es?.close()
        if (!closed) {
          callbacks.onConnectionChange?.('reconnecting')
          retryTimer = window.setTimeout(connect, 1500)
        }
      }
    }
    connect()
    return () => {
      closed = true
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
      mode?: 'auto' | 'revise' | 'create'
      viewport_width?: number
      viewport_height?: number
      base_version?: number
      auto_match_elements?: boolean
      profile_id?: string
      private_assets?: PrivateAssetIn[]
      reference_image_hash?: string | null
      reference_image_hashes?: string[]
      target_components?: SelectedCanvasTarget[]
      sketch_artboard_id?: string | null
    },
  ) =>
    request<RunItem>(`/api/projects/${projectId}/runs`, {
      method: 'POST',
      body: JSON.stringify({
        prompt,
        element_ids,
        private_assets: opts?.private_assets ?? [],
        reference_image_hash: opts?.reference_image_hash ?? null,
        reference_image_hashes: opts?.reference_image_hashes ?? [],
        target_components: opts?.target_components ?? [],
        sketch_artboard_id: opts?.sketch_artboard_id ?? null,
        base_version: opts?.base_version,
        auto_match_elements: opts?.auto_match_elements ?? true,
        profile_id: opts?.profile_id ?? 'clinical-dark',
        mode: opts?.mode ?? 'auto',
        viewport_width: opts?.viewport_width ?? 1440,
        viewport_height: opts?.viewport_height ?? 900,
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
