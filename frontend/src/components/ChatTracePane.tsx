import React, { useEffect, useRef, useState } from 'react'
import {
  AlertTriangle,
  Blocks,
  Check,
  CheckCircle2,
  ChevronDown,
  Clock,
  Crosshair,
  FileText,
  FileWarning,
  Eye,
  ImagePlus,
  Images,
  Layers,
  Link2,
  Pencil,
  Loader2,
  Lock,
  Maximize2,
  MessageSquare,
  Pipette,
  Radio,
  RefreshCw,
  Send,
  Sparkles,
  Square,
  Trash2,
  Undo2,
  X,
} from 'lucide-react'
import { api } from '../api'
import type {
  AttachedReferenceDesign,
  CroppedAssetOut,
  MasterGoBundleOut,
  Project,
  ProjectDesign,
  ProjectPage,
  ProjectVersion,
  RunItem,
  RuntimeConfig,
  SelectedCanvasTarget,
  SharedElement,
  ShellLayout,
  ViewportSpec,
} from '../types'
import { TraceStream } from './TraceCard'
import { VoiceRecorder } from './VoiceRecorder'

const composerRatioKey = 'protoforge_prompt_height_ratio'

function usePromptHeight() {
  const input = useRef<HTMLTextAreaElement>(null)
  const drag = useRef<{ start: number; height: number } | null>(null)
  const [ratio, setRatio] = useState(() => Number(localStorage.getItem(composerRatioKey)) || 0)

  useEffect(() => {
    if (ratio) localStorage.setItem(composerRatioKey, String(ratio))
    else localStorage.removeItem(composerRatioKey)
  }, [ratio])

  function resize(height: number) {
    setRatio(Math.min(0.6, Math.max(84, height) / window.innerHeight))
  }

  const handle = (
    <div
      role="separator"
      tabIndex={0}
      aria-label="调整需求输入框高度"
      aria-orientation="horizontal"
      aria-valuetext={ratio ? `窗口高度的 ${Math.round(ratio * 100)}%` : '自动高度'}
      title="上下拖动调整输入框高度，双击恢复自动高度"
      className="group flex h-4 shrink-0 cursor-row-resize touch-none select-none items-center justify-center focus-visible:outline-blue-500"
      onPointerDown={event => {
        if (!event.isPrimary || event.button !== 0 || !input.current) return
        drag.current = { start: event.clientY, height: input.current.offsetHeight }
        event.currentTarget.setPointerCapture(event.pointerId)
      }}
      onPointerMove={event => {
        if (!drag.current || !event.isPrimary || !event.currentTarget.hasPointerCapture(event.pointerId)) return
        resize(drag.current.height + drag.current.start - event.clientY)
      }}
      onLostPointerCapture={() => { drag.current = null }}
      onDoubleClick={() => setRatio(0)}
      onKeyDown={event => {
        if (event.key === 'Enter') setRatio(0)
        if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') return
        event.preventDefault()
        resize((input.current?.offsetHeight ?? 84) + (event.key === 'ArrowUp' ? 24 : -24))
      }}
    >
      <span className="h-1 w-12 rounded-full bg-slate-400/60 group-hover:bg-blue-500 group-focus-visible:bg-blue-500" />
    </div>
  )
  return { input, handle, height: ratio ? `${ratio * 100}dvh` : undefined }
}

interface ChatTracePaneProps {
  project: Project | null
  activePage?: ProjectPage | null
  projectPages?: ProjectPage[]
  selectedSourcePageIds?: string[]
  onToggleSourcePage?: (pageId: string) => void
  runs: RunItem[]
  versions?: ProjectVersion[]
  selectedVersion: number | null
  runtimeConfig: RuntimeConfig | null
  viewport: ViewportSpec
  shellLayout: ShellLayout
  sseState: 'idle' | 'connected' | 'reconnecting'
  promptDraft: string
  attachedElements: SharedElement[]
  placementCounts?: Map<string, number>
  attachedPrivateAssets: CroppedAssetOut[]
  selectedCanvasTargets?: SelectedCanvasTarget[]
  referenceDesigns?: AttachedReferenceDesign[]
  genMode?: 'revise' | 'redesign'
  onGenModeChange?: (mode: 'revise' | 'redesign') => void
  maxReferences?: number
  isFullPageBuild?: boolean
  uploadingTempRefCount?: number
  onRemoveReferenceDesign?: (key: string) => void
  onOpenDesignLibraryPick?: () => void
  onUploadTempReference?: (file: File) => Promise<void>
  onSaveTempToLibrary?: (design: AttachedReferenceDesign) => void
  referenceImageUrl?: string | null
  projectDesigns?: ProjectDesign[]
  selectedDesignId?: string
  uploadingDesigns?: boolean
  onUploadProjectDesigns?: (files: File[]) => Promise<void>
  onToggleSelectDesign?: (designId: string) => void
  onRenameProjectDesign?: (designId: string, name: string) => Promise<void>
  onDeleteProjectDesign?: (designId: string) => Promise<void>
  onPromptDraftChange: (val: string) => void
  onRemoveAttachedElement: (id: string) => void
  onRemovePrivateAsset: (cropHash: string) => void
  onRemoveSelectedTarget?: (pfId: string) => void
  onClearSelectedTargets?: () => void
  onClearReferenceImage?: () => void
  onOpenElementPicker: () => void
  onOpenDeconstructModal: () => void
  onOpenByokModal: () => void
  onGenerateSfsFromSelection?: (targets: SelectedCanvasTarget[]) => void
  onSubmitPrompt: (prompt: string, elementIds: string[], mode: 'auto' | 'revise' | 'create' | 'redesign') => Promise<void>
  onCancelRun: (runId: string) => Promise<void>
  onRetryRun: (run: RunItem) => Promise<void>
  onExcludeElementAndRetry: (runId: string, elementId: string) => Promise<void>
  onJumpToVersion: (v: number) => void
  onVoiceError: (msg: string) => void
  pickForChatActive?: boolean
  onTogglePickForChat?: () => void
  activeMasterGoBundle?: MasterGoBundleOut | null
  recoverableMasterGoBundle?: MasterGoBundleOut | null
  onClearMasterGoBundle?: () => void
  onRecoverMasterGoBundle?: (bundle: MasterGoBundleOut) => void
}

function parseUtcMs(iso: string): number {
  if (!iso) return Date.now()
  const hasTz = /[zZ]|[+-]\d{2}:?\d{2}$/.test(iso)
  return new Date(hasTz ? iso : `${iso}Z`).getTime()
}

export const ChatTracePane: React.FC<ChatTracePaneProps> = ({
  project,
  activePage = null,
  projectPages = [],
  selectedSourcePageIds = [],
  onToggleSourcePage,
  runs,
  versions = [],
  selectedVersion,
  runtimeConfig,
  viewport,
  shellLayout,
  sseState,
  promptDraft,
  attachedElements,
  placementCounts,
  attachedPrivateAssets,
  selectedCanvasTargets = [],
  referenceDesigns = [],
  genMode: controlledGenMode,
  onGenModeChange,
  maxReferences,
  isFullPageBuild: controlledIsFullPageBuild,
  uploadingTempRefCount = 0,
  onRemoveReferenceDesign,
  onOpenDesignLibraryPick,
  onUploadTempReference,
  onSaveTempToLibrary,
  referenceImageUrl,
  projectDesigns = [],
  selectedDesignId,
  uploadingDesigns = false,
  onUploadProjectDesigns,
  onToggleSelectDesign,
  onRenameProjectDesign,
  onDeleteProjectDesign,
  onPromptDraftChange,
  onRemoveAttachedElement,
  onRemovePrivateAsset,
  onRemoveSelectedTarget,
  onClearSelectedTargets,
  onClearReferenceImage,
  onOpenElementPicker,
  onOpenDeconstructModal,
  onOpenByokModal,
  onGenerateSfsFromSelection,
  onSubmitPrompt,
  onCancelRun,
  onRetryRun,
  onExcludeElementAndRetry,
  onJumpToVersion,
  onVoiceError,
  pickForChatActive = false,
  onTogglePickForChat,
  activeMasterGoBundle = null,
  recoverableMasterGoBundle = null,
  onClearMasterGoBundle,
  onRecoverMasterGoBundle,
}) => {
  const scrollRef = useRef<HTMLDivElement | null>(null)
  const promptSize = usePromptHeight()
  const editor = useRef<HTMLDialogElement>(null)
  const [designsCollapsed, setDesignsCollapsed] = useState(false)
  const [designMenuOpen, setDesignMenuOpen] = useState(false)
  const [uploadingTempRef, setUploadingTempRef] = useState(false)
  const [composerDragOver, setComposerDragOver] = useState(false)
  const [zoomedRefDesign, setZoomedRefDesign] = useState<{ url: string; title: string } | null>(null)
  const [refShiftNotice, setRefShiftNotice] = useState(false)
  const designMenuRef = useRef<HTMLDivElement | null>(null)
  const tempRefInputRef = useRef<HTMLInputElement | null>(null)
  const refCount = referenceDesigns.length > 0 ? referenceDesigns.length : Number(Boolean(referenceImageUrl))
  const attachmentCount = selectedCanvasTargets.length + attachedElements.length + attachedPrivateAssets.length + refCount
  const designPoolInputRef = useRef<HTMLInputElement | null>(null)
  const [previewDesign, setPreviewDesign] = useState<ProjectDesign | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [inspectorTab, setInspectorTab] = useState<'chat' | 'context'>('chat')
  const [internalGenMode, setInternalGenMode] = useState<'revise' | 'redesign'>('revise')
  const genMode = controlledGenMode ?? internalGenMode
  const setGenMode = (next: 'revise' | 'redesign') => {
    if (onGenModeChange) onGenModeChange(next)
    else setInternalGenMode(next)
  }
  const [nowMs, setNowMs] = useState(() => Date.now())

  const isFlowPage = activePage?.page_type === 'flow'
  const isRunning = Boolean(activePage?.is_running ?? project?.is_running)
  const activeRun = runs.find((r) => r.status === 'running') || null
  const visionEnabled = true
  const hasExistingVersion = Boolean(
    activePage ? activePage.current_version > 0 : project && project.current_version > 0,
  )
  const canRedesign = Boolean(
    activePage &&
      activePage.page_type === 'screen' &&
      activePage.current_version === 1 &&
      !isRunning,
  )
  const effectiveBaseline = activePage?.baseline_version ?? project?.baseline_version ?? 0
  const needsFlowSource = isFlowPage && !(selectedVersion ?? effectiveBaseline) && !selectedSourcePageIds.length
  const effectiveRevertNote = activePage?.pending_revert_note ?? project?.pending_revert_note
  const screenPages = projectPages.filter((pg) => pg.page_type === 'screen')
  const hatchedScreenCount = screenPages.filter((pg) => pg.current_version > 0).length
  const pageNameById = new Map(projectPages.map((pg) => [pg.id, pg.name]))

  useEffect(() => {
    if (!onGenModeChange) setInternalGenMode('revise')
  }, [project?.id, activePage?.id, hasExistingVersion, onGenModeChange])

  const effectiveIsFullPageBuild = controlledIsFullPageBuild ?? (!hasExistingVersion || genMode === 'redesign')
  const effectiveMaxRefs = maxReferences ?? (effectiveIsFullPageBuild ? 1 : 3)
  const isUploadingAnyRef = uploadingTempRef || uploadingTempRefCount > 0

  useEffect(() => {
    if (!isRunning) return
    const t = window.setInterval(() => setNowMs(Date.now()), 500)
    return () => window.clearInterval(t)
  }, [isRunning])

  useEffect(() => {
    if (scrollRef.current && inspectorTab === 'chat') {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight
    }
  }, [runs.length, activeRun?.events.length, inspectorTab])

  useEffect(() => {
    if (!designMenuOpen) return
    const close = (e: MouseEvent) => {
      if (designMenuRef.current && !designMenuRef.current.contains(e.target as Node)) {
        setDesignMenuOpen(false)
      }
    }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [designMenuOpen])

  useEffect(() => {
    if (!refShiftNotice) return
    const t = window.setTimeout(() => setRefShiftNotice(false), 3500)
    return () => window.clearTimeout(t)
  }, [refShiftNotice])

  const handleTempRefFile = async (file: File | undefined) => {
    if (!file || !onUploadTempReference || isFlowPage || activeMasterGoBundle) return
    if (!/^image\/(png|jpeg|jpg|webp)$/i.test(file.type)) {
      onVoiceError('仅支持 PNG / JPG / WebP 图片')
      return
    }
    if (file.size > 20 * 1024 * 1024) {
      onVoiceError('参考图体积不能超过 20MB')
      return
    }
    setUploadingTempRef(true)
    setDesignMenuOpen(false)
    try {
      await onUploadTempReference(file)
    } finally {
      setUploadingTempRef(false)
      if (tempRefInputRef.current) tempRefInputRef.current.value = ''
    }
  }

  const handleSend = async () => {
    if (!project || isRunning || submitting || isUploadingAnyRef || needsFlowSource || !promptDraft.trim()) return
    if (genMode === 'redesign' && !canRedesign) return
    setSubmitting(true)
    setInspectorTab('chat')
    try {
      const elemIds = visionEnabled ? attachedElements.map((e) => e.id) : []
      const modeToSend = hasExistingVersion ? genMode : 'create'
      await onSubmitPrompt(promptDraft.trim(), elemIds, modeToSend)
    } finally {
      setSubmitting(false)
    }
  }

  const isFloating = shellLayout === 'floating-figma'
  const isSplitV0 = shellLayout === 'split-v0'
  const isConsole = shellLayout === 'clinical-console'
  const isEditorial = shellLayout === 'editorial-tabs'

  return (
    <div className={`h-full min-w-0 flex flex-col ${isFloating ? 'p-2.5 pl-0' : ''}`}>
      <section
        className={`pf-panel flex-1 min-h-0 flex flex-col min-w-0 overflow-hidden ${
          isFloating
            ? 'rounded-2xl border shadow-xl'
            : isSplitV0
              ? 'border-r'
              : 'border-l'
        }`}
        style={{
          borderColor: 'var(--pf-border)',
          boxShadow: isFloating ? 'var(--pf-shadow-popover)' : undefined,
        }}
      >
        {/* Header — adapts per archetype */}
        <div
          className={`px-3.5 border-b shrink-0 ${
            isSplitV0 || isConsole ? 'py-2 space-y-1.5' : 'pt-3 pb-2.5 space-y-2'
          }`}
          style={{ backgroundColor: 'var(--pf-bg-panel)', borderColor: 'var(--pf-border)' }}
        >
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2 min-w-0">
              <Sparkles className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--pf-accent)' }} />
              <span
                className={`truncate ${
                  isConsole ? 'text-[11px] font-mono uppercase tracking-wider font-semibold' : 'text-xs font-semibold'
                }`}
                style={{ color: 'var(--pf-text)' }}
              >
                {isConsole ? 'AGENT HARNESS · CONSOLE' : 'AI 原型设计助手'}
              </span>
            </div>

            <div className="flex items-center gap-1.5 shrink-0">
              {sseState === 'connected' && isRunning && (
                <span className="pf-pill-info inline-flex items-center gap-1 text-[10px] px-2 py-0.5 rounded-full whitespace-nowrap">
                  <Radio className="w-2.5 h-2.5 animate-pulse" />
                  同步中
                </span>
              )}
              {sseState === 'reconnecting' && isRunning && (
                <span className="pf-pill-warn inline-flex items-center gap-1 text-[10px] px-2 py-0.5 rounded-full whitespace-nowrap">
                  <Loader2 className="w-2.5 h-2.5 animate-spin" />
                  补推
                </span>
              )}
              {/* Compact inline tab toggle for Split-v0 & Editorial */}
              {(isSplitV0 || isEditorial) && (
                <div className="pf-seg-track flex items-center p-0.5 text-[10px]">
                  <button
                    type="button"
                    onClick={() => setInspectorTab('chat')}
                    className={`px-2 py-0.5 cursor-pointer ${
                      inspectorTab === 'chat' ? 'pf-seg-active font-medium' : 'pf-seg-idle'
                    }`}
                  >
                    对话
                  </button>
                  <button
                    type="button"
                    onClick={() => setInspectorTab('context')}
                    className={`px-2 py-0.5 cursor-pointer ${
                      inspectorTab === 'context' ? 'pf-seg-active font-medium' : 'pf-seg-idle'
                    }`}
                  >
                    依据({attachedElements.length + refCount})
                  </button>
                </div>
              )}
            </div>
          </div>

          {/* Full-width segmented tabs for Figma Floating & Clinical Console */}
          {(isFloating || isConsole) && (
            <div
              className="pf-seg-track grid grid-cols-2 gap-1 p-0.5"
              style={{ borderRadius: isFloating ? '9999px' : '2px' }}
            >
              <button
                type="button"
                onClick={() => setInspectorTab('chat')}
                className={`py-1 text-[11px] font-medium flex items-center justify-center gap-1.5 transition cursor-pointer ${
                  inspectorTab === 'chat' ? 'pf-seg-active' : 'pf-seg-idle'
                }`}
                style={{ borderRadius: isFloating ? '9999px' : '2px' }}
              >
                <MessageSquare className="w-3 h-3" />
                {isConsole ? 'TRACE STREAM' : '设计对话'}
              </button>
              <button
                type="button"
                onClick={() => setInspectorTab('context')}
                className={`py-1 text-[11px] font-medium flex items-center justify-center gap-1.5 transition cursor-pointer ${
                  inspectorTab === 'context' ? 'pf-seg-active' : 'pf-seg-idle'
                }`}
                style={{ borderRadius: isFloating ? '9999px' : '2px' }}
              >
                <Layers className="w-3 h-3" />
                {isConsole ? `CONTEXT (${attachedElements.length + refCount})` : `本轮依据 (${attachedElements.length + refCount})`}
              </button>
            </div>
          )}
        </div>

        {/* Revert Baseline Anchor Banner */}
        {effectiveRevertNote && (
          <div className="pf-pill-warn mx-3 mt-2.5 px-3 py-2 rounded-lg text-[11px] flex items-start gap-2 shrink-0">
            <Undo2 className="w-3.5 h-3.5 shrink-0 mt-0.5" />
            <div className="leading-relaxed">
              <span className="font-medium">已回滚基线至 V{effectiveBaseline}：</span>
              下轮发送将锚定 V{effectiveBaseline} 代码并保留历史上下文。
            </div>
          </div>
        )}

        {/* Inspector Body */}
        {inspectorTab === 'context' ? (
          <div className="flex-1 overflow-y-auto p-3.5 space-y-3.5" style={{ backgroundColor: 'var(--pf-bg-subtle)' }}>
            <div className="pf-card p-3.5 space-y-2.5">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold" style={{ color: 'var(--pf-text)' }}>
                  已挂载共享图元
                </span>
                <button
                  type="button"
                  disabled={!visionEnabled || !project || isRunning}
                  onClick={onOpenElementPicker}
                  className="text-[11px] font-medium disabled:opacity-40 cursor-pointer"
                  style={{ color: 'var(--pf-accent-text)' }}
                >
                  + 选择图元
                </button>
              </div>
              {attachedElements.length === 0 ? (
                <p className="text-xs leading-relaxed" style={{ color: 'var(--pf-text-muted)' }}>
                  {visionEnabled
                    ? '暂未挂载图元。点击上方按钮从全员共享图元库选择，或直接发送让系统自动匹配。'
                    : '当前模型为纯文本模式（supports_vision = false），图片图元导入已禁用。'}
                </p>
              ) : (
                <div className="space-y-2">
                  {attachedElements.map((el) => (
                    <div
                      key={el.id}
                      className="p-2 rounded-lg border flex items-start gap-2.5"
                      style={{ backgroundColor: 'var(--pf-bg-subtle)', borderColor: 'var(--pf-border)' }}
                    >
                      <img
                        src={el.image_url}
                        alt={el.name}
                        className="w-14 h-10 rounded object-cover shrink-0 border"
                        style={{ borderColor: 'var(--pf-border)', backgroundColor: 'var(--pf-bg-code)' }}
                      />
                      <div className="min-w-0 flex-1">
                        <div className="text-xs font-medium truncate" style={{ color: 'var(--pf-text)' }}>
                          {el.name}
                        </div>
                        <p className="text-[11px] line-clamp-2 mt-0.5" style={{ color: 'var(--pf-text-muted)' }}>
                          {el.description}
                        </p>
                      </div>
                      <button
                        type="button"
                        onClick={() => onRemoveAttachedElement(el.id)}
                        className="pf-btn-ghost p-1 cursor-pointer"
                      >
                        <X className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="pf-card p-3.5 space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold" style={{ color: 'var(--pf-text)' }}>
                  当前引擎与安全边界
                </span>
                <button
                  type="button"
                  onClick={onOpenByokModal}
                  className="text-[11px] font-medium cursor-pointer"
                  style={{ color: 'var(--pf-accent-text)' }}
                >
                  配置个人 Key
                </button>
              </div>
              <dl className="grid grid-cols-2 gap-2 text-[11px]">
                {[
                  { label: '锁定模型', value: runtimeConfig?.locked_model || 'claude-sonnet-4-6', mono: true },
                  { label: '画布逻辑尺寸', value: `${viewport.width}×${viewport.height}`, mono: true },
                  { label: '工具白名单', value: 'Read / Write / Edit / Glob / Grep', mono: true, success: true },
                  { label: '超时兜底', value: `${runtimeConfig?.task_timeout_sec || 1800}s 强杀回滚`, mono: true },
                ].map((item) => (
                  <div
                    key={item.label}
                    className="p-2 rounded border"
                    style={{ backgroundColor: 'var(--pf-bg-subtle)', borderColor: 'var(--pf-divider)' }}
                  >
                    <dt style={{ color: 'var(--pf-text-muted)' }}>{item.label}</dt>
                    <dd
                      className={`truncate mt-0.5 ${item.mono ? 'font-mono' : ''}`}
                      style={{ color: item.success ? 'var(--pf-success-text)' : 'var(--pf-text)' }}
                    >
                      {item.value}
                    </dd>
                  </div>
                ))}
              </dl>
            </div>
          </div>
        ) : (
          <div
            ref={scrollRef}
            className={`flex-1 overflow-y-auto px-3.5 py-3.5 ${
              isEditorial || isSplitV0 ? 'space-y-5' : 'space-y-4'
            }`}
            style={{
              backgroundColor: isSplitV0 || isEditorial ? 'var(--pf-bg-panel)' : 'var(--pf-bg-subtle)',
            }}
          >
            {!project ? (
              <div className="h-full flex items-center justify-center text-xs" style={{ color: 'var(--pf-text-muted)' }}>
                请先选择或创建一个项目
              </div>
            ) : runs.length === 0 ? (
              <div className="h-full flex flex-col items-center justify-center text-center px-5 space-y-3">
                <div
                  className="w-10 h-10 rounded-xl border flex items-center justify-center"
                  style={{
                    backgroundColor: 'var(--pf-accent-soft)',
                    borderColor: 'var(--pf-accent-border)',
                    color: 'var(--pf-accent-text)',
                  }}
                >
                  <Sparkles className="w-5 h-5" />
                </div>
                <div className="space-y-1">
                  <div className="text-sm font-semibold" style={{ color: 'var(--pf-text)' }}>
                    {isFlowPage
                      ? hasExistingVersion
                        ? '已生成联调原型，随时优化页面跳转与状态流转'
                        : '勾选下方已孵化页面，描述联调跳转关系'
                      : hasExistingVersion
                        ? '已导入原型，随时描述修改意见'
                        : '描述想法，实时见证原型生成'}
                  </div>
                  <p className="text-xs max-w-xs leading-relaxed" style={{ color: 'var(--pf-text-muted)' }}>
                    {isFlowPage
                      ? '将多个单页的最新代码与视觉素材注入联调沙箱，用自然语言串联多屏交互流程。'
                      : '支持自然语言迭代、自动匹配共享图元与多版本同屏对比。'}
                  </p>
                </div>
              </div>
            ) : (
              runs.map((run) => {
                const eventMaxSec = Math.round(
                  run.events.reduce((mx, e) => Math.max(mx, e.duration_ms > 0 ? e.duration_ms : 0), 0) / 1000,
                )
                const wallSec = run.finished_at
                  ? Math.max(
                      0,
                      Math.round(
                        (parseUtcMs(run.finished_at) - parseUtcMs(run.created_at)) / 1000,
                      ),
                    )
                  : 0
                const elapsedSec =
                  run.status === 'running'
                    ? Math.max(0, Math.floor((nowMs - parseUtcMs(run.created_at)) / 1000))
                    : wallSec > 0
                      ? wallSec
                      : eventMaxSec

                const matchedVersion = run.result_version
                  ? versions.find((v) => v.version_num === run.result_version)
                  : undefined
                const versionNote =
                  matchedVersion?.commit_message?.trim() ||
                  matchedVersion?.suggested_commit_message?.trim() ||
                  ''
                const versionPill = run.result_version && (
                  <button
                    onClick={() => onJumpToVersion(run.result_version!)}
                    title={
                      versionNote
                        ? `V${run.result_version}：${versionNote}（点击切换画布）`
                        : `点击切换画布至 V${run.result_version}`
                    }
                    className={`text-[11px] font-mono px-2 py-0.5 border whitespace-nowrap transition cursor-pointer ${
                      selectedVersion === run.result_version
                        ? 'pf-btn-accent-soft font-semibold'
                        : 'pf-pill-success'
                    }`}
                    style={{
                      borderRadius: isFloating ? '9999px' : isConsole ? '2px' : 'var(--pf-radius-sm)',
                    }}
                  >
                    V{run.result_version}
                    {run.baseline_version > 0 ? ` ← V${run.baseline_version}` : ' · 首版'}
                    {selectedVersion === run.result_version ? ' · 当前' : ''}
                  </button>
                )

                return (
                  <div
                    key={run.id}
                    className={`space-y-2.5 ${
                      isEditorial || isSplitV0 ? 'pb-4 border-b last:border-b-0' : ''
                    }`}
                    style={{ borderColor: 'var(--pf-divider)' }}
                  >
                    {/* User Prompt */}
                    {isEditorial || isSplitV0 ? (
                      /* Document-style crisp prompt block (like v0 / Claude) */
                      <div className="space-y-1.5">
                        <div className="flex items-center justify-between text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>
                          <span className="font-semibold uppercase tracking-wider">YOU</span>
                          <span className="font-mono">{elapsedSec}s</span>
                        </div>
                        <p className="text-[13px] font-medium leading-relaxed whitespace-pre-wrap break-words" style={{ color: 'var(--pf-text)' }}>
                          {run.prompt}
                        </p>
                        {run.mastergo_bundle_id && (
                          <div className="flex flex-wrap gap-1.5 pt-0.5">
                            <span
                              className="pf-btn-accent-soft inline-flex items-center gap-1 px-2 py-0.5 text-[10px] rounded"
                              title={`本轮基于 MasterGo 设计快照 ${run.mastergo_bundle_id} 生成`}
                            >
                              <Layers className="w-2.5 h-2.5 shrink-0" />
                              <span>MasterGo 快照</span>
                            </span>
                          </div>
                        )}
                        {run.source_page_ids && run.source_page_ids.length > 0 && (
                          <div className="flex flex-wrap gap-1.5 pt-0.5">
                            {run.source_page_ids.map((spid) => (
                              <span
                                key={`${run.id}-sp-${spid}`}
                                className="pf-btn-accent-soft inline-flex items-center gap-1 px-2 py-0.5 text-[10px]"
                              >
                                <Link2 className="w-2.5 h-2.5 shrink-0" />
                                <span className="max-w-[120px] truncate">{pageNameById.get(spid) || '已删除页面'}</span>
                              </span>
                            ))}
                          </div>
                        )}
                        {run.attached_elements.length > 0 && (
                          <div className="flex flex-wrap gap-1.5 pt-1">
                            {run.attached_elements.map((el) =>
                              el.source === 'reference_design' ? (
                                <div
                                  key={`${run.id}-${el.element_id}-${el.instance_id ?? ""}`}
                                  className="pf-btn-accent-soft inline-flex items-center gap-1.5 pl-1 pr-2 py-0.5 text-[11px]"
                                  title={
                                    el.design_version_num
                                      ? `${el.design_name || el.name} · v${el.design_version_num}`
                                      : `本地临时稿 · ${el.name}`
                                  }
                                >
                                  {el.image_url && <img src={el.image_url} alt={el.name} className="w-4 h-4 rounded object-cover" />}
                                  <span className="max-w-[160px] truncate">
                                    {el.design_version_num
                                      ? `${el.design_name || el.name} · v${el.design_version_num}`
                                      : `本地临时稿 · ${el.name}`}
                                  </span>
                                  {el.design_version_num && el.latest_version_num && el.latest_version_num > el.design_version_num ? (
                                    <span className="text-[9px] px-1 rounded opacity-75 whitespace-nowrap" style={{ backgroundColor: 'var(--pf-bg-subtle)', color: 'var(--pf-text-muted)' }}>
                                      已有新版 v{el.latest_version_num}
                                    </span>
                                  ) : null}
                                </div>
                              ) : el.source === 'canvas_target' ? (
                                <div
                                  key={`${run.id}-${el.element_id}-${el.instance_id ?? ""}`}
                                  className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[11px] border"
                                  style={{
                                    backgroundColor: 'rgba(13, 153, 255, 0.12)',
                                    borderColor: 'rgba(13, 153, 255, 0.4)',
                                    color: 'var(--pf-text)',
                                  }}
                                >
                                  <Crosshair className="w-3 h-3 shrink-0" style={{ color: '#0d99ff' }} />
                                  <span className="max-w-[130px] truncate">{el.name}</span>
                                </div>
                              ) : (
                                <div
                                  key={`${run.id}-${el.element_id}-${el.instance_id ?? ""}`}
                                  className="pf-btn inline-flex items-center gap-1.5 pl-1 pr-1.5 py-0.5 text-[11px]"
                                >
                                  {el.image_url && (
                                    <img src={el.image_url} alt={el.name} className="w-4 h-4 rounded object-cover" />
                                  )}
                                  <span className="max-w-[110px] truncate">{el.name}</span>
                                  {!isRunning && (
                                    <button
                                      type="button"
                                      onClick={() => onExcludeElementAndRetry(run.id, el.element_id)}
                                      className="p-0.5 cursor-pointer hover:opacity-70"
                                    >
                                      <X className="w-3 h-3" />
                                    </button>
                                  )}
                                </div>
                              ),
                            )}
                          </div>
                        )}
                      </div>
                    ) : (
                      /* Bubble-style prompt (Figma Floating / Clinical Console) */
                      <div className="flex justify-end">
                        <div
                          className="pf-user-bubble max-w-[92%] px-3.5 py-2.5 space-y-2"
                          style={{
                            borderRadius: isFloating ? '16px 16px 4px 16px' : '3px',
                          }}
                        >
                          {run.attached_elements.length > 0 && (
                            <div className="flex flex-wrap gap-1.5">
                              {run.attached_elements.map((el) =>
                                el.source === 'reference_design' ? (
                                  <div
                                    key={`${run.id}-${el.element_id}-${el.instance_id ?? ""}`}
                                    className="flex items-center gap-1.5 pl-1 pr-2 py-0.5 rounded bg-black/20 border border-white/25 text-[11px]"
                                    title={
                                      el.design_version_num
                                        ? `${el.design_name || el.name} · v${el.design_version_num}`
                                        : `本地临时稿 · ${el.name}`
                                    }
                                  >
                                    {el.image_url && <img src={el.image_url} alt={el.name} className="w-5 h-5 rounded object-cover" />}
                                    <span className="max-w-[160px] truncate">
                                      {el.design_version_num
                                        ? `${el.design_name || el.name} · v${el.design_version_num}`
                                        : `本地临时稿 · ${el.name}`}
                                    </span>
                                    {el.design_version_num && el.latest_version_num && el.latest_version_num > el.design_version_num ? (
                                      <span className="text-[9px] px-1 rounded bg-white/15 opacity-85 whitespace-nowrap">
                                        已有新版 v{el.latest_version_num}
                                      </span>
                                    ) : null}
                                  </div>
                                ) : el.source === 'canvas_target' ? (
                                  <div
                                    key={`${run.id}-${el.element_id}-${el.instance_id ?? ""}`}
                                    className="flex items-center gap-1 px-2 py-0.5 rounded bg-black/20 border border-white/25 text-[11px]"
                                  >
                                    <Crosshair className="w-3 h-3 shrink-0" />
                                    <span className="max-w-[130px] truncate">{el.name}</span>
                                  </div>
                                ) : (
                                  <div
                                    key={`${run.id}-${el.element_id}-${el.instance_id ?? ""}`}
                                    className="flex items-center gap-1.5 pl-1 pr-1.5 py-0.5 rounded bg-black/20 border border-white/15 text-[11px]"
                                  >
                                    {el.image_url && (
                                      <img src={el.image_url} alt={el.name} className="w-5 h-5 rounded object-cover" />
                                    )}
                                    <span className="max-w-[110px] truncate">{el.name}</span>
                                    {el.auto_matched && (
                                      <span className="text-[9px] px-1 rounded bg-white/15 whitespace-nowrap">自动</span>
                                    )}
                                    {!isRunning && (
                                      <button
                                        type="button"
                                        onClick={() => onExcludeElementAndRetry(run.id, el.element_id)}
                                        className="p-0.5 rounded hover:bg-white/20 cursor-pointer"
                                      >
                                        <X className="w-3 h-3" />
                                      </button>
                                    )}
                                  </div>
                                ),
                              )}
                            </div>
                          )}
                          {run.source_page_ids && run.source_page_ids.length > 0 && (
                            <div className="flex flex-wrap gap-1">
                              {run.source_page_ids.map((spid) => (
                                <span
                                  key={`${run.id}-sp-${spid}`}
                                  className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-black/20 border border-white/20 text-[10px]"
                                >
                                  <Link2 className="w-2.5 h-2.5 shrink-0" />
                                  <span className="max-w-[110px] truncate">{pageNameById.get(spid) || '已删除页面'}</span>
                                </span>
                              ))}
                            </div>
                          )}
                          {run.mastergo_bundle_id && (
                            <div className="flex flex-wrap gap-1">
                              <span
                                className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-black/20 border border-white/25 text-[10px]"
                                title={`本轮基于 MasterGo 设计快照 ${run.mastergo_bundle_id} 生成`}
                              >
                                <Layers className="w-2.5 h-2.5 shrink-0" />
                                <span>MasterGo 快照</span>
                              </span>
                            </div>
                          )}
                          <p className="text-xs leading-relaxed whitespace-pre-wrap break-words">{run.prompt}</p>
                        </div>
                      </div>
                    )}

                    {/* AI Execution Response + Archetype-Native TraceStream */}
                    <div
                      className={
                        isSplitV0 || isEditorial
                          ? 'space-y-2'
                          : 'p-2.5 space-y-2 border'
                      }
                      style={
                        isSplitV0 || isEditorial
                          ? undefined
                          : {
                              backgroundColor: 'var(--pf-bg-panel)',
                              borderColor: 'var(--pf-border)',
                              borderRadius: isFloating ? '14px' : '3px',
                              boxShadow: 'var(--pf-shadow-card)',
                            }
                      }
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5 min-w-0">
                          {run.status === 'running' ? (
                            <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" style={{ color: 'var(--pf-accent)' }} />
                          ) : run.status === 'success' ? (
                            <CheckCircle2 className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--pf-success-text)' }} />
                          ) : (
                            <AlertTriangle className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--pf-danger-text)' }} />
                          )}
                          <span className="text-xs font-medium truncate" style={{ color: 'var(--pf-text)' }}>
                            {run.status === 'running'
                              ? 'AI 安全构建中...'
                              : run.status === 'success'
                                ? `已构建版本 V${run.result_version}`
                                : run.status === 'timeout'
                                  ? '超时已还原上一版'
                                  : run.status === 'cancelled'
                                    ? '任务已中止'
                                    : run.error_code === 'CONCURRENCY_LIMIT'
                                      ? '并发已达上限'
                                      : run.error_code === 'ARTIFACT_INVALID'
                                        ? '校验失败已自动回滚'
                                        : '生成失败已保留上一版'}
                          </span>
                        </div>

                        <div className="flex items-center gap-1.5 shrink-0">
                          {!isSplitV0 && !isEditorial && (
                            <span
                              className="inline-flex items-center gap-1 text-[10px] font-mono tabular-nums"
                              style={{ color: 'var(--pf-text-muted)' }}
                            >
                              <Clock className="w-3 h-3" />
                              {elapsedSec}s
                            </span>
                          )}
                          {versionPill}
                        </div>
                      </div>

                      <TraceStream
                        runId={run.id}
                        events={run.events}
                        isRunning={run.status === 'running'}
                        runStatus={run.status}
                        elapsedSec={elapsedSec}
                        traceStyle="summary-pill"
                      />

                      {run.status !== 'running' && run.status !== 'success' && (
                        <div className="pf-pill-danger mt-2 rounded-lg p-2.5 space-y-2">
                          <div className="text-xs leading-relaxed">
                            {run.error_message_safe || '本次执行未通过校验，上一版本已自动保留完好。'}
                          </div>
                          <div className="flex flex-wrap items-center gap-2">
                            <button
                              onClick={() => onRetryRun(run)}
                              disabled={isRunning}
                              className="pf-btn-primary px-2.5 py-1 disabled:opacity-40 text-xs font-medium flex items-center gap-1.5 cursor-pointer"
                            >
                              <RefreshCw className="w-3 h-3" />
                              一键重试
                            </button>
                            <a
                              href={api.getErrorReportUrl(run.id)}
                              download
                              className="pf-btn px-2.5 py-1 text-xs flex items-center gap-1.5"
                            >
                              <FileWarning className="w-3 h-3" style={{ color: 'var(--pf-warn-text)' }} />
                              导出报错
                            </a>
                          </div>
                        </div>
                      )}
                    </div>
                  </div>
                )
              })
            )}
          </div>
        )}

        {/* Bottom Composer Dock */}
        <div
          className="flex max-h-[80%] shrink-0 flex-col overflow-y-auto border-t px-3 pb-3"
          style={{ backgroundColor: 'var(--pf-bg-panel)', borderColor: 'var(--pf-border)' }}
        >
          {promptSize.handle}
          {hasExistingVersion && (
            <div className="mb-2 flex shrink-0 items-center justify-between gap-2">
              <div
                className="pf-seg-track flex items-center p-0.5"
                style={{ borderRadius: isFloating ? '9999px' : isConsole ? '2px' : 'var(--pf-radius-md)' }}
              >
                <button
                  type="button"
                  disabled={isRunning}
                  onClick={() => setGenMode('revise')}
                  className={`px-2.5 py-0.5 text-[11px] transition cursor-pointer ${
                    genMode === 'revise' ? 'pf-seg-active font-medium' : 'pf-seg-idle'
                  }`}
                  style={{ borderRadius: isFloating ? '9999px' : undefined }}
                >
                  迭代并生成 V{effectiveBaseline + 1}
                </button>
                <button
                  type="button"
                  disabled={!canRedesign}
                  onClick={() => canRedesign && setGenMode('redesign')}
                  className={`px-2.5 py-0.5 text-[11px] transition cursor-pointer ${
                    genMode === 'redesign' ? 'pf-seg-active font-medium' : 'pf-seg-idle'
                  }`}
                  style={{ borderRadius: isFloating ? '9999px' : undefined }}
                  title={
                    canRedesign
                      ? '重新生成并替换当前 V1；设计稿原图和图元可按需挂载'
                      : '仅在页面只有有效 V1 且没有其他任务运行时可用'
                  }
                >
                  从零重构并替换 V1
                </button>
              </div>
              <span className="text-[10px] font-mono" style={{ color: 'var(--pf-text-muted)' }}>
                Ctrl+Enter
              </span>
            </div>
          )}

          <div className="min-h-0 overflow-y-auto">
          {attachmentCount > 0 && (
            <details open className="mb-2 max-h-[15dvh] shrink-0 overflow-y-auto">
              <summary className="cursor-pointer text-xs text-[var(--pf-text-secondary)]">已引用素材（{attachmentCount}）</summary>
              <div className="mt-1 flex flex-wrap items-center gap-1.5">
              {selectedCanvasTargets.map((tc) => (
                <div
                  key={tc.pf_id}
                  title={`画布已选目标：${tc.component_name} (<${tc.tag}> #${tc.pf_id}, ${tc.width}×${tc.height}px)`}
                  className="flex items-center gap-1.5 pl-2 pr-1.5 py-0.5 rounded-md text-[11px] border"
                  style={{
                    backgroundColor: 'rgba(13, 153, 255, 0.12)',
                    borderColor: 'rgba(13, 153, 255, 0.45)',
                    color: 'var(--pf-text)',
                  }}
                >
                  <Crosshair className="w-3 h-3 shrink-0" style={{ color: '#0d99ff' }} />
                  <span className="max-w-[130px] truncate font-medium">{tc.component_name}</span>
                  <span className="text-[9px] font-mono opacity-65">#{tc.pf_id}</span>
                  {onRemoveSelectedTarget && (
                    <button
                      type="button"
                      onClick={() => onRemoveSelectedTarget(tc.pf_id)}
                      title="移除此目标对象"
                      className="p-0.5 rounded cursor-pointer hover:opacity-75"
                    >
                      <X className="w-3 h-3" />
                    </button>
                  )}
                </div>
              ))}
              {selectedCanvasTargets.length > 1 && onClearSelectedTargets && (
                <button
                  type="button"
                  onClick={onClearSelectedTargets}
                  className="text-[10px] px-1.5 py-0.5 rounded hover:underline cursor-pointer"
                  style={{ color: 'var(--pf-text-muted)' }}
                >
                  清空已选 ({selectedCanvasTargets.length})
                </button>
              )}
              {referenceDesigns.length > 0 ? (
                <div className="w-full space-y-1.5">
                  <div className="flex flex-wrap items-center justify-between gap-1.5 text-[10px]">
                    <span
                      className="px-2 py-0.5 rounded-full font-medium border inline-flex items-center gap-1"
                      style={{
                        backgroundColor: 'var(--pf-bg-subtle)',
                        borderColor: 'var(--pf-border)',
                        color: 'var(--pf-text-secondary)',
                      }}
                    >
                      {effectiveIsFullPageBuild
                        ? `首版整页还原 (${referenceDesigns.length}/${effectiveMaxRefs})`
                        : `增量分支融入 (${referenceDesigns.length}/${effectiveMaxRefs}) · 保留现有页面与视口`}
                    </span>
                    {refShiftNotice && (
                      <span style={{ color: 'var(--pf-warn-text)' }}>剩余参考图序号已顺移</span>
                    )}
                  </div>

                  {/* Visual-first thumbnail cards */}
                  <div className="flex flex-wrap gap-2">
                    {referenceDesigns.map((rd, idx) => (
                      <div
                        key={rd.key}
                        className="group relative flex items-center gap-2 p-1.5 pr-2 rounded-xl border transition max-w-[230px]"
                        style={{
                          backgroundColor: 'var(--pf-bg-card)',
                          borderColor: 'var(--pf-border)',
                        }}
                      >
                        <button
                          type="button"
                          onClick={() =>
                            setZoomedRefDesign({
                              url: rd.image_url,
                              title: `图 ${idx + 1} · ${rd.name}${rd.design_version_num ? ` (v${rd.design_version_num})` : ''}`,
                            })
                          }
                          title="点击放大查看参考图"
                          className="relative w-11 h-11 rounded-lg overflow-hidden bg-black/20 shrink-0 cursor-zoom-in border"
                          style={{ borderColor: 'var(--pf-divider)' }}
                        >
                          <img src={rd.image_url} alt={rd.name} className="w-full h-full object-cover" />
                          <span
                            className="absolute top-0.5 left-0.5 px-1 rounded text-[9px] font-mono font-semibold text-white"
                            style={{ backgroundColor: 'var(--pf-accent)' }}
                          >
                            图{idx + 1}
                          </span>
                        </button>
                        <div className="min-w-0 flex-1 space-y-0.5">
                          <div className="text-[11px] font-medium truncate" title={`${rd.name} (${rd.width}×${rd.height})`}>
                            {rd.name}
                          </div>
                          <div className="flex items-center gap-1 text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>
                            {rd.source === 'library' && rd.design_version_num ? (
                              <span className="font-mono">v{rd.design_version_num}</span>
                            ) : (
                              <span>临时图</span>
                            )}
                            {rd.source === 'library' && rd.is_latest === false && (
                              <span className="pf-pill-warn px-1 rounded text-[9px]">非最新</span>
                            )}
                            {rd.source === 'temp' && onSaveTempToLibrary && (
                              <button
                                type="button"
                                onClick={() => onSaveTempToLibrary(rd)}
                                className="underline hover:opacity-100 opacity-80 cursor-pointer"
                                style={{ color: 'var(--pf-accent)' }}
                                title="将此临时参考图存入团队设计稿库"
                              >
                                存入库
                              </button>
                            )}
                          </div>
                        </div>
                        {onRemoveReferenceDesign && (
                          <button
                            type="button"
                            onClick={() => {
                              if (idx === 0 && referenceDesigns.length > 1) {
                                setRefShiftNotice(true)
                              }
                              onRemoveReferenceDesign(rd.key)
                            }}
                            className="p-0.5 rounded-md hover:bg-black/10 cursor-pointer self-start opacity-70 hover:opacity-100"
                            title="移除参考图"
                          >
                            <X className="w-3.5 h-3.5" />
                          </button>
                        )}
                      </div>
                    ))}
                  </div>

                  {/* Contextual Prompt Guidance Chips for V2+ incremental branch integration */}
                  {!effectiveIsFullPageBuild && !isFlowPage && (
                    <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                      <span className="text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>
                        快捷描述：
                      </span>
                      {[
                        referenceDesigns.length > 1
                          ? '点击当前页面按钮后弹出「图 1」，确认后进入「图 2」'
                          : '点击当前页面指定按钮后，以弹窗/抽屉形式展示「图 1」',
                        '保留现有主界面和交互逻辑，新增入口切换到「图 1」并返回',
                      ].map((chip) => (
                        <button
                          key={chip}
                          type="button"
                          onClick={() => {
                            const sep = promptDraft.trim() ? '\n' : ''
                            onPromptDraftChange((promptDraft + sep + chip).slice(0, 5000))
                          }}
                          className="px-2 py-0.5 rounded-full text-[10px] border transition hover:border-[var(--pf-accent)] cursor-pointer"
                          style={{
                            backgroundColor: 'var(--pf-bg-subtle)',
                            borderColor: 'var(--pf-border)',
                            color: 'var(--pf-text-secondary)',
                          }}
                        >
                          + {chip}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              ) : referenceImageUrl ? (
                <div className="pf-btn-accent-soft flex items-center gap-1.5 pl-1 pr-2 py-0.5 text-[11px]">
                  <img src={referenceImageUrl} alt="设计稿参考" className="w-5 h-5 rounded object-cover" />
                  <span className="max-w-[110px] truncate">设计稿原图</span>
                  {onClearReferenceImage && (
                    <button
                      type="button"
                      onClick={onClearReferenceImage}
                      className="p-0.5 rounded cursor-pointer hover:opacity-80"
                    >
                      <X className="w-3 h-3" />
                    </button>
                  )}
                </div>
              ) : null}
              {attachedElements.map((el) => (
                <div
                  key={el.id}
                  className="pf-btn-accent-soft flex items-center gap-1.5 pl-1 pr-2 py-0.5 text-[11px]"
                >
                  <img src={el.image_url} alt={el.name} className="w-5 h-5 rounded object-cover" />
                  <span className="max-w-[120px] truncate">{el.name}</span>
                  {(placementCounts?.get(el.id) ?? 0) > 1 && <span>×{placementCounts?.get(el.id)}</span>}
                  <button
                    type="button"
                    onClick={() => onRemoveAttachedElement(el.id)}
                    className="p-0.5 rounded cursor-pointer hover:opacity-80"
                  >
                    <X className="w-3 h-3" />
                  </button>
                </div>
              ))}
              {attachedPrivateAssets.map((pa) => (
                <div
                  key={pa.crop_hash}
                  title={`私有裁片 · ${pa.width}×${pa.height}px`}
                  className="pf-btn-accent-soft flex items-center gap-1.5 pl-1 pr-2 py-0.5 text-[11px]"
                >
                  <img src={pa.image_url} alt={pa.name} className="w-5 h-5 rounded object-cover" />
                  <span className="max-w-[120px] truncate">{pa.name}</span>
                  <span className="text-[9px] opacity-75">私有</span>
                  <button
                    type="button"
                    onClick={() => onRemovePrivateAsset(pa.crop_hash)}
                    className="p-0.5 rounded cursor-pointer hover:opacity-80"
                  >
                    <X className="w-3 h-3" />
                  </button>
                </div>
              ))}
              </div>
            </details>
          )}

          {project && isFlowPage ? (
            <div
              className="mb-2 max-h-[22dvh] shrink-0 overflow-y-auto px-2.5 py-2 rounded-lg border text-[11px] space-y-1.5"
              style={{
                backgroundColor: 'var(--pf-bg-subtle)',
                borderColor: 'var(--pf-border)',
              }}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1 font-medium" style={{ color: 'var(--pf-text-secondary)' }}>
                  <Link2 className="w-3.5 h-3.5" style={{ color: 'var(--pf-accent)' }} />
                  <span>已孵化页面</span>
                  <span className="opacity-70">({hatchedScreenCount}/{screenPages.length})</span>
                  {selectedSourcePageIds.length > 0 && (
                    <span className="pf-btn-accent-soft px-1.5 py-0.2 text-[10px] rounded-full">
                      已选 {selectedSourcePageIds.length}
                    </span>
                  )}
                </span>
                <span className="text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>
                  {hasExistingVersion ? '不勾选则仅修改当前联调' : '请至少勾选一个已生成的单页'}
                </span>
              </div>

              {screenPages.length > 0 && (
                <div className="max-h-32 overflow-y-auto space-y-1 pr-0.5">
                  {screenPages.map((pg) => {
                    const hatched = pg.current_version > 0
                    const checked = hatched && selectedSourcePageIds.includes(pg.id)
                    return (
                      <div
                        key={pg.id}
                        onClick={() => {
                          if (!hatched || isRunning) return
                          onToggleSourcePage?.(pg.id)
                        }}
                        title={
                          hatched
                            ? `勾选「${pg.name}」最新 V${pg.current_version} 注入联调沙箱`
                            : '该页面尚未孵化（V0），请先在左侧单页中生成至少 V1'
                        }
                        className={`flex items-center justify-between gap-2 px-2 py-1 rounded-md border transition ${
                          !hatched
                            ? 'opacity-50 cursor-not-allowed'
                            : isRunning
                              ? 'opacity-65 cursor-not-allowed'
                              : checked
                                ? 'ring-1 ring-[var(--pf-accent)] cursor-pointer'
                                : 'cursor-pointer hover:opacity-90'
                        }`}
                        style={{
                          borderColor: checked ? 'var(--pf-accent)' : 'var(--pf-border)',
                          backgroundColor: 'var(--pf-bg-elevated)',
                        }}
                      >
                        <div className="flex items-center gap-1.5 min-w-0">
                          <span
                            className={`w-3.5 h-3.5 rounded flex items-center justify-center border shrink-0 ${
                              checked
                                ? 'bg-[var(--pf-accent)] border-[var(--pf-accent)] text-white'
                                : 'border-[var(--pf-border-strong)] text-transparent'
                            }`}
                          >
                            <Check className="w-2.5 h-2.5" />
                          </span>
                          <span className="truncate text-[11px] font-medium" style={{ color: 'var(--pf-text)' }}>
                            {pg.name}
                          </span>
                        </div>

                        {hatched ? (
                          <select
                            disabled
                            value={pg.current_version}
                            onClick={(e) => e.stopPropagation()}
                            title="初版默认使用最新版本"
                            aria-label={`${pg.name} 版本`}
                            className="pf-btn px-1.5 py-0.5 text-[10px] font-mono opacity-75 cursor-not-allowed shrink-0"
                          >
                            <option value={pg.current_version}>V{pg.current_version} (最新)</option>
                          </select>
                        ) : (
                          <span
                            className="text-[10px] px-1.5 py-0.5 rounded shrink-0"
                            style={{ color: 'var(--pf-text-muted)', backgroundColor: 'var(--pf-bg-subtle)' }}
                          >
                            未孵化
                          </span>
                        )}
                      </div>
                    )
                  })}
                </div>
              )}

              {hatchedScreenCount === 0 ? (
                <div className="text-[10px] leading-snug" style={{ color: 'var(--pf-text-muted)' }}>
                  请先在左侧单页中至少孵化出 1 个页面（V1 及以上），再来联调原型勾选组合。
                </div>
              ) : selectedSourcePageIds.length === 0 && !hasExistingVersion ? (
                <div className="text-[10px] leading-snug" style={{ color: 'var(--pf-text-muted)' }}>
                  💡 勾选要联调的已孵化页面，再用自然语言描述它们之间的跳转与交互逻辑。
                </div>
              ) : null}

              {selectedSourcePageIds.length > 3 && (
                <div className="text-[10px] leading-snug" style={{ color: 'var(--pf-warn-text)' }}>
                  ⚠️ 联调超过 3 个页面会显著增加上下文体积与生成耗时（当前已选 {selectedSourcePageIds.length} 页，仍可直接提交）。
                </div>
              )}
            </div>
          ) : project && onUploadProjectDesigns ? (
            <div
              className="mb-2 max-h-[22dvh] shrink-0 overflow-y-auto px-2.5 py-1.5 rounded-lg border text-[11px] space-y-1.5"
              style={{
                backgroundColor: 'var(--pf-bg-subtle)',
                borderColor: 'var(--pf-border)',
              }}
            >
              <div className="flex flex-wrap items-center justify-between gap-2 gap-y-1">
                <button type="button" disabled={!projectDesigns.length} aria-expanded={!designsCollapsed} onClick={() => setDesignsCollapsed(!designsCollapsed)} className="inline-flex items-center gap-1 font-medium whitespace-nowrap enabled:cursor-pointer" style={{ color: 'var(--pf-text-secondary)' }}>
                  {projectDesigns.length > 0 && <ChevronDown className={`size-3 shrink-0 ${designsCollapsed ? '-rotate-90' : ''}`} />}
                  <Images className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--pf-accent)' }} />
                  <span className="whitespace-nowrap">本页设计稿池</span>
                  <span className="opacity-70 whitespace-nowrap">({projectDesigns.length})</span>
                  {selectedDesignId && (
                    <span className="pf-btn-accent-soft px-1.5 py-0.2 text-[10px] rounded-full">
                      已选 1 张
                    </span>
                  )}
                </button>
                <div className="flex items-center gap-1.5 shrink-0">
                  <button
                    type="button"
                    onClick={() => designPoolInputRef.current?.click()}
                    disabled={!project || isRunning || uploadingDesigns || Boolean(activeMasterGoBundle)}
                    title={
                      activeMasterGoBundle
                        ? '已绑定 MasterGo 快照，如需混用请先点击 × 解除绑定'
                        : '可批量上传 PNG/JPG，每次生成只使用一张设计稿'
                    }
                    className="pf-btn px-2 py-0.5 text-[10px] flex items-center gap-1 whitespace-nowrap shrink-0 cursor-pointer disabled:opacity-45"
                  >
                    {uploadingDesigns ? (
                      <Loader2 className="w-3 h-3 animate-spin" style={{ color: 'var(--pf-accent)' }} />
                    ) : (
                      <ImagePlus className="w-3 h-3" style={{ color: 'var(--pf-accent)' }} />
                    )}
                    <span>+ 上传设计稿</span>
                  </button>
                </div>
              </div>

              {!designsCollapsed && projectDesigns.length > 0 && (
                <div className={`flex items-center gap-1.5 overflow-x-auto pb-0.5 ${activeMasterGoBundle ? 'opacity-50 pointer-events-none' : ''}`}>
                  {projectDesigns.map((d) => {
                    const checked = selectedDesignId === d.id
                    return (
                      <div
                        key={d.id}
                        className={`group relative shrink-0 w-[92px] rounded-md border overflow-hidden transition cursor-pointer ${
                          checked ? 'ring-1 ring-[var(--pf-accent)]' : ''
                        }`}
                        style={{
                          borderColor: checked ? 'var(--pf-accent)' : 'var(--pf-border)',
                          backgroundColor: 'var(--pf-bg-elevated)',
                        }}
                        onClick={() => onToggleSelectDesign?.(d.id)}
                        title={`${d.name} (${d.width}×${d.height}) · 点击切换本轮参考图，再次点击取消`}
                      >
                        <div className="relative h-12 bg-black/25 flex items-center justify-center overflow-hidden">
                          <img src={d.image_url} alt={d.name} className="w-full h-full object-cover" />
                          <span
                            className={`absolute top-1 left-1 w-4 h-4 rounded flex items-center justify-center border text-[9px] ${
                              checked
                                ? 'bg-[var(--pf-accent)] border-[var(--pf-accent)] text-white'
                                : 'bg-black/45 border-white/40 text-transparent'
                            }`}
                          >
                            <Check className="w-2.5 h-2.5" />
                          </span>
                          <div
                            className="absolute top-1 right-1 hidden group-hover:flex items-center gap-0.5 bg-black/70 rounded px-0.5 py-0.5"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <button
                              type="button"
                              onClick={() => setPreviewDesign(d)}
                              title="查看大图"
                              className="p-0.5 text-white/85 hover:text-white cursor-pointer"
                            >
                              <Eye className="w-2.5 h-2.5" />
                            </button>
                            {onRenameProjectDesign && (
                              <button
                                type="button"
                                onClick={async () => {
                                  const nextName = window.prompt('重命名设计稿：', d.name)
                                  if (nextName && nextName.trim() && nextName.trim() !== d.name) {
                                    await onRenameProjectDesign(d.id, nextName.trim())
                                  }
                                }}
                                title="重命名"
                                className="p-0.5 text-white/85 hover:text-white cursor-pointer"
                              >
                                <Pencil className="w-2.5 h-2.5" />
                              </button>
                            )}
                            {onDeleteProjectDesign && (
                              <button
                                type="button"
                                onClick={() => onDeleteProjectDesign(d.id)}
                                title="删除设计稿"
                                className="p-0.5 text-rose-300 hover:text-rose-200 cursor-pointer"
                              >
                                <Trash2 className="w-2.5 h-2.5" />
                              </button>
                            )}
                          </div>
                        </div>
                        <div className="px-1.5 py-0.5 text-[10px] truncate" style={{ color: 'var(--pf-text)' }}>
                          {d.name}
                        </div>
                      </div>
                    )
                  })}
                </div>
              )}

              {!designsCollapsed && projectDesigns.length > 0 && (
                <div className="text-[10px] leading-snug" style={{ color: 'var(--pf-text-muted)' }}>
                  每次选择一张设计稿。多页面请分别生成单页，再到「联调原型」组合。
                </div>
              )}
            </div>
          ) : null}

          </div>
          <input
            ref={designPoolInputRef}
            type="file"
            multiple
            accept="image/png,image/jpeg,image/webp"
            className="hidden"
            onChange={async (e) => {
              const list = Array.from(e.target.files || [])
              e.target.value = ''
              if (list.length > 0 && onUploadProjectDesigns) {
                setDesignsCollapsed(false)
                await onUploadProjectDesigns(list)
              }
            }}
          />

          {previewDesign && (
            <div
              className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-6"
              onClick={() => setPreviewDesign(null)}
            >
              <div
                className="relative max-w-[90vw] max-h-[88vh] rounded-xl border overflow-hidden shadow-2xl flex flex-col"
                style={{ backgroundColor: 'var(--pf-bg-elevated)', borderColor: 'var(--pf-border)' }}
                onClick={(e) => e.stopPropagation()}
              >
                <div
                  className="px-3.5 py-2 border-b flex items-center justify-between gap-4 text-xs"
                  style={{ borderColor: 'var(--pf-border)', color: 'var(--pf-text)' }}
                >
                  <span className="font-medium truncate">
                    {previewDesign.name} ({previewDesign.width}×{previewDesign.height})
                  </span>
                  <button
                    type="button"
                    onClick={() => setPreviewDesign(null)}
                    className="p-1 rounded hover:opacity-80 cursor-pointer"
                  >
                    <X className="w-4 h-4" />
                  </button>
                </div>
                <div className="p-3 overflow-auto flex items-center justify-center bg-black/30">
                  <img
                    src={previewDesign.image_url}
                    alt={previewDesign.name}
                    className="max-w-full max-h-[76vh] object-contain"
                  />
                </div>
              </div>
            </div>
          )}

          {activeMasterGoBundle && (
            <div className="space-y-1.5 mb-1.5">
              <div
                className="rounded-lg border px-2.5 py-1.5 flex items-center justify-between gap-2 text-[11px]"
                style={{
                  backgroundColor: 'var(--pf-accent-soft)',
                  borderColor: 'var(--pf-accent)',
                  color: 'var(--pf-text)',
                }}
              >
                <div className="flex items-center gap-1.5 min-w-0">
                  <Layers className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--pf-accent)' }} />
                  <span className="font-medium truncate">
                    MasterGo 快照：{activeMasterGoBundle.frame_name || activeMasterGoBundle.layer_id}
                  </span>
                  <span className="text-[10px] font-mono shrink-0 opacity-75">
                    {activeMasterGoBundle.canvas_width}×{activeMasterGoBundle.canvas_height} · {activeMasterGoBundle.section_count}分区
                  </span>
                </div>
                {onClearMasterGoBundle && (
                  <button
                    type="button"
                    onClick={onClearMasterGoBundle}
                    title="解除当前对话的 MasterGo 快照绑定（不删除后端快照）"
                    className="p-0.5 rounded hover:opacity-75 cursor-pointer shrink-0"
                  >
                    <X className="w-3.5 h-3.5" />
                  </button>
                )}
              </div>
              <div
                className="rounded-md border px-2.5 py-1 text-[10px] leading-snug"
                style={{
                  backgroundColor: 'var(--pf-bg-subtle)',
                  borderColor: 'var(--pf-border)',
                  color: 'var(--pf-text-muted)',
                }}
              >
                当前已绑定 MasterGo 快照，本轮仅使用该快照生成 V1；如需混用请先点击 <code>×</code> 解除绑定
              </div>
            </div>
          )}

          {!activeMasterGoBundle &&
            recoverableMasterGoBundle &&
            activePage?.page_type === 'screen' &&
            activePage.current_version === 0 &&
            activePage.baseline_version === 0 &&
            onRecoverMasterGoBundle && (
              <div
                className="rounded-lg border px-2.5 py-1.5 flex items-center justify-between gap-2 text-[11px]"
                style={{
                  backgroundColor: 'var(--pf-bg-subtle)',
                  borderColor: 'var(--pf-border-strong)',
                  color: 'var(--pf-text-secondary)',
                }}
              >
                <span className="truncate">
                  检测到未过期 MasterGo 快照「{recoverableMasterGoBundle.frame_name || recoverableMasterGoBundle.layer_id}」
                </span>
                <button
                  type="button"
                  onClick={() => onRecoverMasterGoBundle(recoverableMasterGoBundle)}
                  className="pf-btn px-2 py-0.5 text-[10px] font-medium shrink-0 cursor-pointer"
                >
                  恢复绑定
                </button>
              </div>
            )}

          <div
            onDragOver={(e) => {
              if (!isFlowPage && !activeMasterGoBundle && e.dataTransfer.types.includes('Files')) {
                e.preventDefault()
                setComposerDragOver(true)
              }
            }}
            onDragLeave={(e) => {
              if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
                setComposerDragOver(false)
              }
            }}
            onDrop={(e) => {
              setComposerDragOver(false)
              const f = e.dataTransfer.files?.[0]
              if (f) {
                e.preventDefault()
                if (isFlowPage || activeMasterGoBundle) {
                  onVoiceError(isFlowPage ? '联调页不支持直接挂载设计稿' : '已绑定 MasterGo 快照，请先解除绑定')
                  return
                }
                void handleTempRefFile(f)
              }
            }}
            className="pf-input relative flex min-h-[140px] flex-col overflow-visible transition"
            style={{
              borderRadius: isFloating ? '14px' : isConsole ? '2px' : isEditorial ? '12px' : 'var(--pf-radius-md)',
              boxShadow: isEditorial ? 'var(--pf-shadow-card)' : undefined,
              borderColor: composerDragOver ? 'var(--pf-accent)' : undefined,
            }}
          >
            {composerDragOver && (
              <div
                className="absolute inset-1 z-20 rounded-xl border-2 border-dashed flex items-center justify-center gap-2 text-xs font-medium pointer-events-none backdrop-blur-xs"
                style={{
                  borderColor: 'var(--pf-accent)',
                  backgroundColor: 'color-mix(in srgb, var(--pf-bg-panel) 88%, transparent)',
                  color: 'var(--pf-accent)',
                }}
              >
                <ImagePlus className="w-4 h-4" />
                <span>松手挂载为本轮临时参考图（默认不入共享库）</span>
              </div>
            )}
            <button
              type="button"
              className="pf-btn absolute top-1.5 right-1.5 z-10 cursor-pointer p-1.5"
              title="放大编辑"
              aria-label="放大编辑"
              onClick={() => editor.current?.showModal()}
            >
              <Maximize2 className="size-3.5" />
            </button>
            <textarea
              ref={promptSize.input}
              value={promptDraft}
              maxLength={5000}
              onChange={(e) => onPromptDraftChange(e.target.value)}
              onPaste={(e) => {
                const items = e.clipboardData?.items
                if (!items) return
                for (let i = 0; i < items.length; i++) {
                  const it = items[i]
                  if (it.kind === 'file' && it.type.startsWith('image/')) {
                    const f = it.getAsFile()
                    if (f) {
                      e.preventDefault()
                      if (isFlowPage || activeMasterGoBundle) {
                        onVoiceError(isFlowPage ? '联调页不支持粘贴设计稿' : '已绑定 MasterGo 快照，请先解除绑定')
                        return
                      }
                      void handleTempRefFile(f)
                      return
                    }
                  }
                }
              }}
              onKeyDown={(e) => {
                if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
                  e.preventDefault()
                  handleSend()
                }
              }}
              disabled={!project || isRunning}
              rows={isSplitV0 ? 2 : 3}
              placeholder={
                !project
                  ? '请先选择或创建项目...'
                  : isRunning
                    ? 'AI 任务运行中...'
                    : isFlowPage
                      ? hasExistingVersion && genMode === 'revise'
                        ? `描述要在联调原型 V${selectedVersion ?? effectiveBaseline} 上调整的跳转、状态同步或交互...`
                        : '例如：以患者列表为首页，点击卡片进入诊断详情，点击返回按钮回到列表...'
                      : hasExistingVersion && genMode === 'revise'
                        ? `描述要在 V${selectedVersion ?? effectiveBaseline} 上调整的布局、交互或数据...`
                        : '描述你的页面交互需求...'
              }
              className="w-full min-h-[84px] max-h-[50dvh] pl-3 pr-10 py-2.5 bg-transparent text-sm focus:outline-none resize-none leading-relaxed disabled:opacity-50 [field-sizing:content]"
              style={{ color: 'var(--pf-text)', height: promptSize.height, maxHeight: promptSize.height ? '60dvh' : undefined }}
            />

            <div
              className="shrink-0 px-2.5 py-2 border-t flex flex-wrap items-center justify-between gap-2"
              style={{ backgroundColor: 'var(--pf-bg-subtle)', borderColor: 'var(--pf-divider)' }}
            >
              <div className="flex items-center gap-1.5">
                <VoiceRecorder
                  disabled={!project || isRunning}
                  onTranscribed={(txt) => {
                    const sep = promptDraft.trim() ? ' ' : ''
                    onPromptDraftChange((promptDraft + sep + txt).slice(0, 5000))
                  }}
                  onError={onVoiceError}
                />

                {onTogglePickForChat && (
                  <button
                    type="button"
                    onClick={onTogglePickForChat}
                    disabled={!project || isRunning || !hasExistingVersion}
                    title="吸管点选画布元素 (Alt+S)"
                    aria-label="吸管点选画布元素"
                    className={`pf-btn w-7 h-7 flex items-center justify-center shrink-0 disabled:opacity-40 cursor-pointer transition ${
                      pickForChatActive ? 'shadow-2xs' : ''
                    }`}
                    style={
                      pickForChatActive
                        ? {
                            backgroundColor: 'var(--pf-mode-define-bg)',
                            borderColor: 'var(--pf-mode-define-border)',
                            color: 'var(--pf-mode-define-text)',
                          }
                        : undefined
                    }
                  >
                    <Pipette
                      className="w-3.5 h-3.5 shrink-0"
                      style={{ color: pickForChatActive ? 'var(--pf-mode-define-text)' : 'var(--pf-accent)' }}
                    />
                  </button>
                )}

                <input
                  ref={tempRefInputRef}
                  type="file"
                  accept="image/png,image/jpeg,image/webp"
                  className="hidden"
                  onChange={(e) => void handleTempRefFile(e.target.files?.[0])}
                />

                {(onOpenDesignLibraryPick || onUploadTempReference) && (
                  <div className="relative" ref={designMenuRef}>
                    <button
                      type="button"
                      onClick={() => setDesignMenuOpen((v) => !v)}
                      disabled={!project || isRunning || isFlowPage || Boolean(activeMasterGoBundle) || isUploadingAnyRef}
                      title={
                        isFlowPage
                          ? '联调页不支持挂载参考设计稿'
                          : activeMasterGoBundle
                            ? '已绑定 MasterGo 快照，如需混用请先点击 × 解除绑定'
                            : '从团队设计稿库选择或临时上传参考图（V1 限 1 张，V2+ 最多 3 张）'
                      }
                      className="pf-btn px-2 py-1 text-[11px] flex items-center gap-1 whitespace-nowrap shrink-0 disabled:opacity-45 cursor-pointer"
                    >
                      {isUploadingAnyRef ? (
                        <Loader2 className="w-3 h-3 animate-spin shrink-0" style={{ color: 'var(--pf-accent)' }} />
                      ) : (
                        <Images className="w-3 h-3 shrink-0" style={{ color: 'var(--pf-accent)' }} />
                      )}
                      <span>{isUploadingAnyRef ? '上传中...' : '设计稿'}</span>
                    </button>
                    {designMenuOpen && (
                      <div className="pf-popover absolute left-0 bottom-9 w-56 py-1.5 z-50 text-xs shadow-xl">
                        {onOpenDesignLibraryPick && (
                          <button
                            type="button"
                            onClick={() => {
                              setDesignMenuOpen(false)
                              onOpenDesignLibraryPick()
                            }}
                            className="w-full px-3 py-2 text-left flex items-center gap-2 hover:bg-[var(--pf-bg-card-hover)] cursor-pointer"
                          >
                            <Images className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--pf-accent)' }} />
                            <div>
                              <div className="font-medium">从设计稿库选择</div>
                              <div className="text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>团队共享 · 版本可追溯</div>
                            </div>
                          </button>
                        )}
                        {onUploadTempReference && (
                          <button
                            type="button"
                            onClick={() => tempRefInputRef.current?.click()}
                            className="w-full px-3 py-2 text-left flex items-center gap-2 hover:bg-[var(--pf-bg-card-hover)] cursor-pointer"
                          >
                            <ImagePlus className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--pf-accent)' }} />
                            <div>
                              <div className="font-medium">本地上传临时参考图</div>
                              <div className="text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>默认仅本轮有效，不污染共享库</div>
                            </div>
                          </button>
                        )}
                      </div>
                    )}
                  </div>
                )}

                <button
                  type="button"
                  onClick={onOpenElementPicker}
                  disabled={!project || isRunning || !visionEnabled || isFlowPage || Boolean(activeMasterGoBundle)}
                  title={
                    isFlowPage
                      ? '联调页不支持挂载共享图元'
                      : activeMasterGoBundle
                        ? '已绑定 MasterGo 快照，如需混用请先点击 × 解除绑定'
                        : undefined
                  }
                  className="pf-btn px-2 py-1 text-[11px] flex items-center gap-1 whitespace-nowrap shrink-0 disabled:opacity-45 cursor-pointer"
                >
                  {!visionEnabled ? (
                    <Lock className="w-3 h-3 shrink-0" style={{ color: 'var(--pf-warn-text)' }} />
                  ) : (
                    <Blocks className="w-3 h-3 shrink-0" style={{ color: 'var(--pf-accent)' }} />
                  )}
                  <span>图元</span>
                </button>

                <button
                  type="button"
                  onClick={onOpenDeconstructModal}
                  disabled={!project || isRunning || isFlowPage || Boolean(activeMasterGoBundle)}
                  title={
                    isFlowPage
                      ? '联调页不支持拆图元'
                      : activeMasterGoBundle
                        ? '已绑定 MasterGo 快照，如需混用请先点击 × 解除绑定'
                        : '上传设计稿并精准拆解图元带入本轮对话'
                  }
                  className="pf-btn px-2 py-1 text-[11px] flex items-center gap-1 whitespace-nowrap shrink-0 disabled:opacity-45 cursor-pointer"
                >
                  <Sparkles className="w-3 h-3 shrink-0" style={{ color: 'var(--pf-accent)' }} />
                  <span>拆图元</span>
                </button>
                {onGenerateSfsFromSelection && (
                  <button
                    type="button"
                    disabled={!project || isRunning || selectedCanvasTargets.length === 0}
                    onClick={() => onGenerateSfsFromSelection(selectedCanvasTargets)}
                    title={
                      selectedCanvasTargets.length > 0
                        ? `为画布已选的 ${selectedCanvasTargets.length} 个组件导出交互需求文档`
                        : '先点选画布组件或在左侧引用控件，再导出交互需求'
                    }
                    className="pf-btn px-2 py-1 text-[11px] flex items-center gap-1 whitespace-nowrap shrink-0 disabled:opacity-45 cursor-pointer"
                  >
                    <FileText className="w-3 h-3 shrink-0" style={{ color: 'var(--pf-accent)' }} />
                    <span>导出交互需求{selectedCanvasTargets.length > 0 ? ` (${selectedCanvasTargets.length})` : ''}</span>
                  </button>
                )}
              </div>

              <div className="flex items-center gap-2 shrink-0">
                {isRunning && activeRun ? (
                  <button
                    type="button"
                    onClick={() => onCancelRun(activeRun.id)}
                    className="pf-pill-danger px-3 py-1 rounded-md text-xs font-medium flex items-center gap-1.5 whitespace-nowrap cursor-pointer"
                  >
                    <Square className="w-3 h-3 fill-current shrink-0" />
                    停止
                  </button>
                ) : (
                  <button
                    type="button"
                    onClick={handleSend}
                    disabled={!project || isRunning || submitting || isUploadingAnyRef || needsFlowSource || !promptDraft.trim() || (genMode === 'redesign' && !canRedesign)}
                    className="pf-btn-primary px-3 py-1.5 disabled:opacity-40 text-xs font-medium flex items-center gap-1.5 whitespace-nowrap cursor-pointer disabled:cursor-not-allowed"
                    style={{
                      borderRadius: isFloating ? '9999px' : isConsole ? '2px' : 'var(--pf-radius-sm)',
                    }}
                  >
                    <Send className="w-3.5 h-3.5 shrink-0" />
                    <span>
                      {genMode === 'redesign'
                        ? '重构并替换 V1'
                        : hasExistingVersion
                          ? `迭代并生成 V${effectiveBaseline + 1}`
                          : '生成 V1'}
                    </span>
                  </button>
                )}
              </div>
            </div>
          </div>
        </div>
      </section>
      <dialog
        ref={editor}
        aria-label="编辑需求描述"
        className="pf-panel m-auto w-[min(900px,92vw)] rounded-2xl p-5 shadow-xl backdrop:bg-black/40"
        onKeyDown={event => event.stopPropagation()}
        onClose={() => promptSize.input.current?.focus()}
      >
        <div className="mb-3 flex items-center justify-between">
          <h2 className="font-semibold">编辑需求描述</h2>
          <button type="button" aria-label="关闭编辑" className="pf-btn cursor-pointer p-1" onClick={() => editor.current?.close()}><X className="size-4" /></button>
        </div>
        <textarea
          autoFocus
          aria-label="需求描述"
          className="pf-input h-[60dvh] w-full resize-none p-4 text-base leading-relaxed outline-none"
          maxLength={5000}
          value={promptDraft}
          readOnly={!project || isRunning}
          onChange={event => onPromptDraftChange(event.target.value)}
        />
        <div className="mt-3 flex items-center justify-between gap-2 text-xs">
          <span>{promptDraft.length} / 5000 字 · 已引用 {attachmentCount} 项素材，{isFlowPage ? `${selectedSourcePageIds.length} 个源页面` : `${refCount} 张设计稿`}</span>
          <button type="button" className="pf-btn-primary shrink-0 cursor-pointer px-4 py-2" onClick={() => editor.current?.close()}>完成编辑</button>
        </div>
      </dialog>
      {zoomedRefDesign && (
        <div
          onClick={() => setZoomedRefDesign(null)}
          className="fixed inset-0 z-[70] bg-black/85 backdrop-blur-xs flex flex-col items-center justify-center p-6 cursor-zoom-out"
        >
          <div className="mb-3 flex items-center gap-3 text-white text-xs">
            <span className="font-medium">{zoomedRefDesign.title}</span>
            <span className="opacity-65">点击任意处关闭</span>
          </div>
          <img
            src={zoomedRefDesign.url}
            alt={zoomedRefDesign.title}
            className="max-w-[92vw] max-h-[82vh] object-contain rounded-lg shadow-2xl"
          />
        </div>
      )}
    </div>
  )
}
