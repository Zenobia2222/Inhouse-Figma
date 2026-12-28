import type {
  CropRect,
  DeconstructExtractOut,
  DeconstructItem,
  DeconstructJobDoneEvent,
  DeconstructJobOut,
  DeconstructJobTraceEvent,
  ElementKind,
  SharedElement,
} from '../types'

export interface EditableDeconstructNode extends DeconstructItem {
  checked: boolean
  origin: 'ai' | 'manual'
  linkedElementId: string | null
  autoMatched: boolean
  element_kind: ElementKind
  matched_element_kind?: ElementKind | null
}

export interface DeconstructProgressStep {
  seq: number
  card_type: string
  status: string
  label: string
  duration_ms?: number
}

export interface MappedExtractNodes {
  nodes: EditableDeconstructNode[]
  autoHitCount: number
  privateCount: number
}

export function clampRect(rect: CropRect, maxW: number, maxH: number): CropRect {
  const x = Math.max(0, Math.min(Math.max(0, maxW - 4), Math.round(rect.x)))
  const y = Math.max(0, Math.min(Math.max(0, maxH - 4), Math.round(rect.y)))
  const w = Math.max(4, Math.min(maxW - x, Math.round(rect.w)))
  const h = Math.max(4, Math.min(maxH - y, Math.round(rect.h)))
  return { x, y, w, h }
}

export function mapExtractResultToNodes(
  res: DeconstructExtractOut,
  imageDims: { width: number; height: number },
  sharedElements: SharedElement[],
): MappedExtractNodes {
  const sharedById = new Map(sharedElements.map((s) => [s.id, s]))
  let autoHitCount = 0
  // Keep shared matches first. Include local textures up to the existing
  // submission limit, without defaulting a full screen or control into a crop.
  const sharedCount = res.items.filter(
    (item) => item.matched_element_id && sharedById.has(item.matched_element_id),
  ).length
  let privateCount = 0
  const nodes: EditableDeconstructNode[] = res.items.map((item) => {
    const hitEl = item.matched_element_id ? sharedById.get(item.matched_element_id) || null : null
    const hitId = hitEl ? hitEl.id : null
    if (hitId) autoHitCount += 1
    const matchedKind: ElementKind | null =
      item.matched_element_kind ?? hitEl?.element_kind ?? null
    const effKind: ElementKind =
      matchedKind ?? (item.element_kind === 'texture' ? 'texture' : 'control')
    const box = clampRect(item.rect, imageDims.width, imageDims.height)
    const includeLocal =
      !hitId &&
      effKind === 'texture' &&
      !item.matched_element_id &&
      box.w > 0 &&
      box.h > 0 &&
      box.w * box.h < (imageDims.width * imageDims.height) / 2 &&
      sharedCount + privateCount < 50
    if (includeLocal) privateCount += 1
    return {
      ...item,
      checked: Boolean(hitId) || includeLocal,
      origin: 'ai',
      linkedElementId: hitId,
      autoMatched: Boolean(hitId),
      element_kind: effKind,
      matched_element_kind: matchedKind,
    }
  })
  return { nodes, autoHitCount, privateCount }
}

export function formatDeconstructTraceStep(event: DeconstructJobTraceEvent): string {
  const { card_type: cardType, status } = event
  if (cardType === 'thread') {
    return '已启动 Codex 图元拆解会话'
  }
  if (cardType === 'item') {
    if (status === 'started') return '正在裁切检查局部视觉区域'
    if (status === 'completed') return '已完成局部区域裁切核验'
    if (status === 'failed') return '局部区域检查未命中，继续分析'
    return '正在检查设计稿区域'
  }
  if (cardType === 'turn') {
    if (status === 'completed') return '已完成整图扫描与共享库匹配'
    if (status === 'failed') return '本轮分析异常终止'
    return '正在规划图元边界与分类'
  }
  if (cardType === 'error') {
    return '执行过程中收到异常信号'
  }
  return '正在分析设计稿视觉结构'
}

export interface DeconstructModalLiveContext {
  open: boolean
  projectId: string | null
  sourceHash: string | null
}

export interface DeconstructUploadToken {
  sessionId: number
  uploadId: number
  projectId: string
}

export interface DeconstructPromoteToken {
  sessionId: number
  promoteId: number
  projectId: string
  sourceHash: string
}

export interface DeconstructModalSession {
  getEditVersion: () => number
  markEdit: () => number
  resetForImage: () => void
  resetSession: () => void
  beginUpload: (projectId: string) => DeconstructUploadToken
  isUploadRequestCurrent: (token: DeconstructUploadToken) => boolean
  isUploadCurrent: (token: DeconstructUploadToken, ctx: DeconstructModalLiveContext) => boolean
  beginPromote: (projectId: string, sourceHash: string) => DeconstructPromoteToken
  isPromoteRequestCurrent: (token: DeconstructPromoteToken) => boolean
  isPromoteCurrent: (token: DeconstructPromoteToken, ctx: DeconstructModalLiveContext) => boolean
}

/**
 * Pure async guard for DesignDeconstructModal user edits, image uploads,
 * and single-node promote actions.
 *
 * Ensures drag moves and promote starts bump `localEditVersion` immediately
 * (before pointerup or async awaits) and prevents stale upload/promote
 * responses from mutating the modal after close, project switch, or image switch.
 */
export function createDeconstructModalSession(): DeconstructModalSession {
  let sessionId = 0
  let uploadId = 0
  let promoteId = 0
  let editVersion = 0

  return {
    getEditVersion: () => editVersion,
    markEdit: () => {
      editVersion += 1
      return editVersion
    },
    resetForImage: () => {
      uploadId += 1
      promoteId += 1
      editVersion = 0
    },
    resetSession: () => {
      sessionId += 1
      uploadId += 1
      promoteId += 1
      editVersion = 0
    },
    beginUpload: (projectId: string) => {
      uploadId += 1
      return { sessionId, uploadId, projectId }
    },
    isUploadRequestCurrent: (token: DeconstructUploadToken) =>
      token.sessionId === sessionId && token.uploadId === uploadId,
    isUploadCurrent: (token: DeconstructUploadToken, ctx: DeconstructModalLiveContext) =>
      ctx.open &&
      token.sessionId === sessionId &&
      token.uploadId === uploadId &&
      ctx.projectId === token.projectId,
    beginPromote: (projectId: string, sourceHash: string) => {
      // Protect manual user intent before any async crop/promote await begins.
      editVersion += 1
      promoteId += 1
      return { sessionId, promoteId, projectId, sourceHash }
    },
    isPromoteRequestCurrent: (token: DeconstructPromoteToken) =>
      token.sessionId === sessionId && token.promoteId === promoteId,
    isPromoteCurrent: (token: DeconstructPromoteToken, ctx: DeconstructModalLiveContext) =>
      ctx.open &&
      token.sessionId === sessionId &&
      token.promoteId === promoteId &&
      ctx.projectId === token.projectId &&
      ctx.sourceHash === token.sourceHash,
  }
}

export interface DeconstructJobClient {
  createDeconstructJob: (projectId: string, sourceHash: string) => Promise<DeconstructJobOut>
  getDeconstructJob: (projectId: string, jobId: string) => Promise<DeconstructJobOut>
  cancelDeconstructJob: (projectId: string, jobId: string) => Promise<DeconstructJobOut>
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
  ) => () => void
}

export interface DeconstructJobState {
  extracting: boolean
  activeJobId: string | null
  connectionState: 'idle' | 'connected' | 'reconnecting'
  progressSteps: DeconstructProgressStep[]
  currentStageLabel: string
}

export interface DeconstructJobContext {
  open: boolean
  projectId: string | null
  sourceHash: string | null
  localEditVersion: number
}

export interface DeconstructJobCallbacks {
  getContext: () => DeconstructJobContext
  onStateChange: (state: DeconstructJobState) => void
  onResult: (result: DeconstructExtractOut) => void
  onSkippedDueToLocalEdit: (result: DeconstructExtractOut) => void
  onError: (message: string, errorCode?: string | null) => void
  onCancelled: () => void
}

export interface DeconstructJobController {
  start: (projectId: string, sourceHash: string) => Promise<void>
  cancel: () => Promise<void>
  reset: (cancelActive?: boolean) => void
  getState: () => DeconstructJobState
}

const INITIAL_STATE: DeconstructJobState = {
  extracting: false,
  activeJobId: null,
  connectionState: 'idle',
  progressSteps: [],
  currentStageLabel: '',
}

/**
 * Pure async state machine for deconstruct jobs.
 *
 * Enforces a 6-way staleness guard (open, requestId, projectId, sourceHash,
 * jobId, localEditVersion) so late events or responses from a superseded or
 * cancelled job can never clear a newer job's busy state or clobber manual
 * bounding boxes drawn by the user while waiting.
 */
export function createDeconstructJobController(
  client: DeconstructJobClient,
  callbacks: DeconstructJobCallbacks,
): DeconstructJobController {
  let state: DeconstructJobState = { ...INITIAL_STATE }
  let requestCounter = 0
  let unsubscribe: (() => void) | null = null
  let activeSession: {
    requestId: number
    projectId: string
    sourceHash: string
    jobId: string | null
    startedEditVersion: number
    pendingCancel: boolean
  } | null = null

  const emitState = (next: DeconstructJobState) => {
    state = next
    callbacks.onStateChange(state)
  }

  const closeStream = () => {
    if (unsubscribe) {
      unsubscribe()
      unsubscribe = null
    }
  }

  const isCurrent = (
    requestId: number,
    projectId: string,
    sourceHash: string,
    jobId?: string | null,
  ): boolean => {
    if (!activeSession || activeSession.requestId !== requestId) return false
    const ctx = callbacks.getContext()
    if (!ctx.open) return false
    if (ctx.projectId !== projectId || ctx.sourceHash !== sourceHash) return false
    if (jobId !== undefined && activeSession.jobId !== null && activeSession.jobId !== jobId) {
      return false
    }
    return true
  }

  const finishIfCurrent = (requestId: number) => {
    if (!activeSession || activeSession.requestId !== requestId) return
    closeStream()
    activeSession = null
    emitState({
      ...state,
      extracting: false,
      activeJobId: null,
      connectionState: 'idle',
    })
  }

  const handleTerminalJob = (
    requestId: number,
    projectId: string,
    sourceHash: string,
    startedEditVersion: number,
    job: DeconstructJobOut,
  ) => {
    if (!isCurrent(requestId, projectId, sourceHash, job.id)) return
    finishIfCurrent(requestId)
    if (job.status === 'success' && job.result) {
      const latestCtx = callbacks.getContext()
      if (latestCtx.localEditVersion !== startedEditVersion) {
        callbacks.onSkippedDueToLocalEdit(job.result)
      } else {
        callbacks.onResult(job.result)
      }
      return
    }
    if (job.status === 'cancelled') {
      callbacks.onCancelled()
      return
    }
    callbacks.onError(job.error_message || '图元拆解失败', job.error_code)
  }

  const start = async (projectId: string, sourceHash: string) => {
    const ctx = callbacks.getContext()
    if (!ctx.open || ctx.projectId !== projectId || ctx.sourceHash !== sourceHash) return

    // Supersede any existing stream before launching the new job.
    closeStream()
    requestCounter += 1
    const requestId = requestCounter
    const startedEditVersion = ctx.localEditVersion
    const session = {
      requestId,
      projectId,
      sourceHash,
      jobId: null as string | null,
      startedEditVersion,
      pendingCancel: false,
    }
    activeSession = session
    emitState({
      extracting: true,
      activeJobId: null,
      connectionState: 'connected',
      progressSteps: [],
      currentStageLabel: '正在提交图元拆解任务...',
    })

    let created: DeconstructJobOut
    try {
      created = await client.createDeconstructJob(projectId, sourceHash)
    } catch (err) {
      if (!isCurrent(requestId, projectId, sourceHash)) return
      finishIfCurrent(requestId)
      const msg = err instanceof Error ? err.message : '图元拆解启动失败'
      callbacks.onError(msg)
      return
    }

    // If cancelled or superseded while POST /jobs was in flight, clean up the backend job.
    if (session.pendingCancel || !isCurrent(requestId, projectId, sourceHash)) {
      void client.cancelDeconstructJob(projectId, created.id).catch(() => {})
      return
    }

    session.jobId = created.id
    if (created.status !== 'running') {
      handleTerminalJob(requestId, projectId, sourceHash, startedEditVersion, created)
      return
    }

    emitState({
      ...state,
      extracting: true,
      activeJobId: created.id,
      connectionState: 'connected',
      currentStageLabel: '已创建拆解任务，正在连接进度流...',
    })

    unsubscribe = client.subscribeDeconstructJobStream(projectId, created.id, {
      afterSeq: created.last_seq,
      onConnectionChange: (connState) => {
        if (!isCurrent(requestId, projectId, sourceHash, created.id)) return
        emitState({
          ...state,
          connectionState: connState,
        })
      },
      onTrace: (event) => {
        if (!isCurrent(requestId, projectId, sourceHash, created.id)) return
        const label = formatDeconstructTraceStep(event)
        const nextSteps = state.progressSteps.some((step) => step.seq === event.seq)
          ? state.progressSteps
          : [
              ...state.progressSteps.slice(-19),
              {
                seq: event.seq,
                card_type: event.card_type,
                status: event.status,
                label,
                duration_ms: event.duration_ms,
              },
            ]
        emitState({
          ...state,
          progressSteps: nextSteps,
          currentStageLabel: label,
        })
      },
      onDone: (doneEvent) => {
        if (!isCurrent(requestId, projectId, sourceHash, created.id)) return
        closeStream()
        if (doneEvent.status === 'cancelled') {
          finishIfCurrent(requestId)
          callbacks.onCancelled()
          return
        }
        if (doneEvent.status === 'failed') {
          finishIfCurrent(requestId)
          callbacks.onError(doneEvent.error_message || '图元拆解失败', doneEvent.error_code)
          return
        }
        void client
          .getDeconstructJob(projectId, created.id)
          .then((finalJob) => {
            handleTerminalJob(requestId, projectId, sourceHash, startedEditVersion, finalJob)
          })
          .catch((err) => {
            if (!isCurrent(requestId, projectId, sourceHash, created.id)) return
            finishIfCurrent(requestId)
            const msg = err instanceof Error ? err.message : '获取拆解结果失败'
            callbacks.onError(msg)
          })
      },
    })
  }

  const cancel = async () => {
    const prev = activeSession
    if (!prev) return
    prev.pendingCancel = true
    requestCounter += 1
    closeStream()
    activeSession = null
    emitState({
      ...state,
      extracting: false,
      activeJobId: null,
      connectionState: 'idle',
    })
    callbacks.onCancelled()
    if (prev.jobId) {
      await client.cancelDeconstructJob(prev.projectId, prev.jobId).catch(() => {})
    }
  }

  const reset = (cancelActive = true) => {
    const prev = activeSession
    if (prev) {
      prev.pendingCancel = true
      if (cancelActive && prev.jobId) {
        void client.cancelDeconstructJob(prev.projectId, prev.jobId).catch(() => {})
      }
    }
    requestCounter += 1
    closeStream()
    activeSession = null
    emitState({ ...INITIAL_STATE })
  }

  return {
    start,
    cancel,
    reset,
    getState: () => state,
  }
}
