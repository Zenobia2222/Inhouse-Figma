import React, { useEffect, useRef, useState } from 'react'
import {
  AlertTriangle,
  Blocks,
  CheckCircle2,
  Clock,
  Crosshair,
  FileCode2,
  FileWarning,
  ImagePlus,
  Layers,
  Loader2,
  Lock,
  MessageSquare,
  Radio,
  RefreshCw,
  Send,
  Sparkles,
  Square,
  Undo2,
  X,
  Zap,
} from 'lucide-react'
import { api } from '../api'
import { getShellArchetypeMeta } from '../themes'
import type {
  CroppedAssetOut,
  ExperimentProfile,
  Project,
  RunItem,
  RuntimeConfig,
  SelectedCanvasTarget,
  SharedElement,
  ShellLayout,
  SketchStatusOut,
  ViewportSpec,
} from '../types'
import { TraceStream } from './TraceCard'
import { VoiceRecorder } from './VoiceRecorder'

interface ChatTracePaneProps {
  project: Project | null
  runs: RunItem[]
  selectedVersion: number | null
  runtimeConfig: RuntimeConfig | null
  profiles: ExperimentProfile[]
  selectedProfileId: string
  viewport: ViewportSpec
  shellLayout: ShellLayout
  sseState: 'idle' | 'connected' | 'reconnecting'
  promptDraft: string
  attachedElements: SharedElement[]
  attachedPrivateAssets: CroppedAssetOut[]
  selectedCanvasTargets?: SelectedCanvasTarget[]
  referenceImageUrl?: string | null
  sketchStatus?: SketchStatusOut | null
  selectedSketchArtboardId?: string | null
  importingSketch?: boolean
  compilingSketch?: boolean
  onSelectSketchArtboard?: (artboardId: string | null) => void
  onImportSketchFile?: (file: File) => Promise<void>
  onCompileSketchArtboard?: (artboardId: string) => Promise<void>
  onUploadReferencePng?: (file: File) => Promise<void>
  onPromptDraftChange: (val: string) => void
  onSelectProfileId: (id: string) => void
  onRemoveAttachedElement: (id: string) => void
  onRemovePrivateAsset: (cropHash: string) => void
  onRemoveSelectedTarget?: (pfId: string) => void
  onClearSelectedTargets?: () => void
  onClearReferenceImage?: () => void
  onOpenElementPicker: () => void
  onOpenDeconstructModal: () => void
  onOpenByokModal: () => void
  onSubmitPrompt: (prompt: string, elementIds: string[], mode: 'auto' | 'revise' | 'create') => Promise<void>
  onCancelRun: (runId: string) => Promise<void>
  onRetryRun: (run: RunItem) => Promise<void>
  onExcludeElementAndRetry: (runId: string, elementId: string) => Promise<void>
  onJumpToVersion: (v: number) => void
  onVoiceError: (msg: string) => void
}

function parseUtcMs(iso: string): number {
  if (!iso) return Date.now()
  const hasTz = /[zZ]|[+-]\d{2}:?\d{2}$/.test(iso)
  return new Date(hasTz ? iso : `${iso}Z`).getTime()
}

export const ChatTracePane: React.FC<ChatTracePaneProps> = ({
  project,
  runs,
  selectedVersion,
  runtimeConfig,
  profiles,
  selectedProfileId,
  viewport,
  shellLayout,
  sseState,
  promptDraft,
  attachedElements,
  attachedPrivateAssets,
  selectedCanvasTargets = [],
  referenceImageUrl,
  sketchStatus,
  selectedSketchArtboardId,
  importingSketch = false,
  compilingSketch = false,
  onSelectSketchArtboard,
  onImportSketchFile,
  onCompileSketchArtboard,
  onUploadReferencePng,
  onPromptDraftChange,
  onSelectProfileId,
  onRemoveAttachedElement,
  onRemovePrivateAsset,
  onRemoveSelectedTarget,
  onClearSelectedTargets,
  onClearReferenceImage,
  onOpenElementPicker,
  onOpenDeconstructModal,
  onOpenByokModal,
  onSubmitPrompt,
  onCancelRun,
  onRetryRun,
  onExcludeElementAndRetry,
  onJumpToVersion,
  onVoiceError,
}) => {
  const scrollRef = useRef<HTMLDivElement | null>(null)
  const sketchInputRef = useRef<HTMLInputElement | null>(null)
  const refPngInputRef = useRef<HTMLInputElement | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [inspectorTab, setInspectorTab] = useState<'chat' | 'context'>('chat')
  const [genMode, setGenMode] = useState<'revise' | 'create'>('revise')
  const [nowMs, setNowMs] = useState(() => Date.now())

  const archetype = getShellArchetypeMeta(shellLayout)
  const isRunning = Boolean(project?.is_running)
  const activeRun = runs.find((r) => r.status === 'running') || null
  const visionEnabled = true
  const hasExistingVersion = Boolean(project && project.current_version > 0)

  useEffect(() => {
    setGenMode(hasExistingVersion ? 'revise' : 'create')
  }, [project?.id, hasExistingVersion])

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

  const handleSend = async () => {
    if (!project || isRunning || submitting || !promptDraft.trim()) return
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
                    依据({attachedElements.length})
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
                {isConsole ? `CONTEXT (${attachedElements.length})` : `本轮依据 (${attachedElements.length})`}
              </button>
            </div>
          )}
        </div>

        {/* Revert Baseline Anchor Banner */}
        {project?.pending_revert_note && (
          <div className="pf-pill-warn mx-3 mt-2.5 px-3 py-2 rounded-lg text-[11px] flex items-start gap-2 shrink-0">
            <Undo2 className="w-3.5 h-3.5 shrink-0 mt-0.5" />
            <div className="leading-relaxed">
              <span className="font-medium">已回滚基线至 V{project.baseline_version}：</span>
              下轮发送将锚定 V{project.baseline_version} 代码并保留历史上下文。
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
                  { label: '超时兜底', value: `${runtimeConfig?.task_timeout_sec || 600}s 强杀回滚`, mono: true },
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
                    {hasExistingVersion ? '已导入原型，随时描述修改意见' : '描述想法，实时见证原型生成'}
                  </div>
                  <p className="text-xs max-w-xs leading-relaxed" style={{ color: 'var(--pf-text-muted)' }}>
                    支持自然语言迭代、自动匹配共享图元与多版本同屏对比。
                  </p>
                </div>
              </div>
            ) : (
              runs.map((run) => {
                const elapsedSec =
                  run.status === 'running'
                    ? Math.max(0, Math.floor((nowMs - parseUtcMs(run.created_at)) / 1000))
                    : run.finished_at
                      ? Math.max(
                          0,
                          Math.round(
                            (parseUtcMs(run.finished_at) - parseUtcMs(run.created_at)) / 1000,
                          ),
                        )
                      : 0

                const versionPill = run.result_version && (
                  <button
                    onClick={() => onJumpToVersion(run.result_version!)}
                    title={`点击切换画布至 V${run.result_version}`}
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
                        {run.attached_elements.length > 0 && (
                          <div className="flex flex-wrap gap-1.5 pt-1">
                            {run.attached_elements.map((el) =>
                              el.source === 'canvas_target' ? (
                                <div
                                  key={`${run.id}-${el.element_id}`}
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
                                  key={`${run.id}-${el.element_id}`}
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
                                el.source === 'canvas_target' ? (
                                  <div
                                    key={`${run.id}-${el.element_id}`}
                                    className="flex items-center gap-1 px-2 py-0.5 rounded bg-black/20 border border-white/25 text-[11px]"
                                  >
                                    <Crosshair className="w-3 h-3 shrink-0" />
                                    <span className="max-w-[130px] truncate">{el.name}</span>
                                  </div>
                                ) : (
                                  <div
                                    key={`${run.id}-${el.element_id}`}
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
                                    : '校验失败已自动回滚'}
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
                        elapsedSec={elapsedSec}
                        traceStyle={archetype.traceStyle}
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
          className={`p-3 border-t shrink-0 space-y-2 ${isEditorial ? 'p-3.5' : ''}`}
          style={{ backgroundColor: 'var(--pf-bg-panel)', borderColor: 'var(--pf-border)' }}
        >
          {hasExistingVersion && (
            <div className="flex items-center justify-between gap-2">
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
                  迭代 V{project?.baseline_version}
                </button>
                <button
                  type="button"
                  disabled={isRunning}
                  onClick={() => setGenMode('create')}
                  className={`px-2.5 py-0.5 text-[11px] transition cursor-pointer ${
                    genMode === 'create' ? 'pf-seg-active font-medium' : 'pf-seg-idle'
                  }`}
                  style={{ borderRadius: isFloating ? '9999px' : undefined }}
                >
                  从零重构
                </button>
              </div>
              <span className="text-[10px] font-mono" style={{ color: 'var(--pf-text-muted)' }}>
                Ctrl+Enter
              </span>
            </div>
          )}

          {(selectedCanvasTargets.length > 0 || attachedElements.length > 0 || attachedPrivateAssets.length > 0 || referenceImageUrl) && (
            <div className="flex flex-wrap items-center gap-1.5">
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
              {referenceImageUrl && (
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
              )}
              {attachedElements.map((el) => (
                <div
                  key={el.id}
                  className="pf-btn-accent-soft flex items-center gap-1.5 pl-1 pr-2 py-0.5 text-[11px]"
                >
                  <img src={el.image_url} alt={el.name} className="w-5 h-5 rounded object-cover" />
                  <span className="max-w-[120px] truncate">{el.name}</span>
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
          )}

          {sketchStatus?.imported && sketchStatus.artboards.length > 0 && (
            <div
              className="mb-2 px-2.5 py-1.5 rounded-lg border flex flex-wrap items-center gap-1.5 text-[11px]"
              style={{
                backgroundColor: 'var(--pf-bg-subtle)',
                borderColor: 'var(--pf-border)',
              }}
            >
              <span
                className="inline-flex items-center gap-1 font-medium shrink-0"
                style={{ color: 'var(--pf-accent)' }}
                title={sketchStatus.filename || '已导入 Sketch 源文档'}
              >
                <FileCode2 className="w-3.5 h-3.5" />
                <span>Sketch</span>
              </span>
              <select
                value={selectedSketchArtboardId || ''}
                onChange={(e) => onSelectSketchArtboard?.(e.target.value || null)}
                disabled={!project || isRunning || compilingSketch}
                aria-label="选择 Sketch 画板"
                className="pf-btn px-1.5 py-0.5 text-[11px] flex-1 min-w-[120px] max-w-[220px] truncate cursor-pointer"
              >
                <option value="">（不附带 Sketch 画板）</option>
                {sketchStatus.artboards.map((ab) => (
                  <option key={ab.id} value={ab.id}>
                    {ab.name} ({ab.width}×{ab.height})
                  </option>
                ))}
              </select>
              {selectedSketchArtboardId && onCompileSketchArtboard && (
                <button
                  type="button"
                  onClick={() => onCompileSketchArtboard(selectedSketchArtboardId)}
                  disabled={!project || isRunning || compilingSketch}
                  title="零 LLM 确定性编译，1 秒直出像素级 1:1 HTML 基线版本"
                  className="pf-btn-accent-soft px-2 py-0.5 text-[11px] flex items-center gap-1 whitespace-nowrap shrink-0 cursor-pointer disabled:opacity-45"
                >
                  {compilingSketch ? (
                    <Loader2 className="w-3 h-3 animate-spin" />
                  ) : (
                    <Zap className="w-3 h-3" />
                  )}
                  <span>1秒直出1:1</span>
                </button>
              )}
              {onUploadReferencePng && (
                <button
                  type="button"
                  onClick={() => refPngInputRef.current?.click()}
                  disabled={!project || isRunning}
                  title="附加视觉参考 PNG（与 Sketch 结构 Spec 互补，提高视觉还原度）"
                  className="pf-btn px-1.5 py-0.5 text-[11px] flex items-center gap-1 whitespace-nowrap shrink-0 cursor-pointer disabled:opacity-45"
                >
                  <ImagePlus className="w-3 h-3" style={{ color: 'var(--pf-accent)' }} />
                  <span>+参考PNG</span>
                </button>
              )}
            </div>
          )}

          <input
            ref={sketchInputRef}
            type="file"
            accept=".sketch"
            className="hidden"
            onChange={async (e) => {
              const f = e.target.files?.[0]
              e.target.value = ''
              if (f && onImportSketchFile) {
                await onImportSketchFile(f)
              }
            }}
          />
          <input
            ref={refPngInputRef}
            type="file"
            accept="image/png,image/jpeg,image/webp"
            className="hidden"
            onChange={async (e) => {
              const f = e.target.files?.[0]
              e.target.value = ''
              if (f && onUploadReferencePng) {
                await onUploadReferencePng(f)
              }
            }}
          />

          <div
            className="pf-input overflow-hidden transition"
            style={{
              borderRadius: isFloating ? '14px' : isConsole ? '2px' : isEditorial ? '12px' : 'var(--pf-radius-md)',
              boxShadow: isEditorial ? 'var(--pf-shadow-card)' : undefined,
            }}
          >
            <textarea
              value={promptDraft}
              maxLength={5000}
              onChange={(e) => onPromptDraftChange(e.target.value)}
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
                    : hasExistingVersion && genMode === 'revise'
                      ? `描述要在 V${selectedVersion ?? project.baseline_version} 上调整的布局、交互或数据...`
                      : '描述你的页面交互需求...'
              }
              className="w-full px-3 pt-2.5 pb-1.5 bg-transparent text-xs focus:outline-none resize-none leading-relaxed disabled:opacity-50"
              style={{ color: 'var(--pf-text)' }}
            />

            <div
              className="px-2.5 py-2 border-t flex flex-wrap items-center justify-between gap-2"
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

                <button
                  type="button"
                  onClick={onOpenElementPicker}
                  disabled={!project || isRunning || !visionEnabled}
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
                  disabled={!project || isRunning}
                  title="上传设计稿并精准拆解图元带入本轮对话"
                  className="pf-btn px-2 py-1 text-[11px] flex items-center gap-1 whitespace-nowrap shrink-0 disabled:opacity-45 cursor-pointer"
                >
                  <Sparkles className="w-3 h-3 shrink-0" style={{ color: 'var(--pf-accent)' }} />
                  <span>拆图元</span>
                </button>

                {onImportSketchFile && (
                  <button
                    type="button"
                    onClick={() => sketchInputRef.current?.click()}
                    disabled={!project || isRunning || importingSketch}
                    title="上传设计师原版 .sketch 源文档，提取精确坐标/色值/渐变/文案与原图素材"
                    className="pf-btn px-2 py-1 text-[11px] flex items-center gap-1 whitespace-nowrap shrink-0 disabled:opacity-45 cursor-pointer"
                  >
                    {importingSketch ? (
                      <Loader2 className="w-3 h-3 shrink-0 animate-spin" style={{ color: 'var(--pf-accent)' }} />
                    ) : (
                      <FileCode2 className="w-3 h-3 shrink-0" style={{ color: 'var(--pf-accent)' }} />
                    )}
                    <span>Sketch</span>
                  </button>
                )}

                {profiles.length > 0 && (
                  <select
                    value={selectedProfileId}
                    onChange={(e) => onSelectProfileId(e.target.value)}
                    disabled={!project || isRunning}
                    title="AI 生成规范配置包（Profile）"
                    aria-label="生成规范配置包"
                    className="pf-btn px-2 py-1 text-[11px] focus:outline-none cursor-pointer max-w-[125px] truncate"
                  >
                    {profiles.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name.split(' ')[0]}
                      </option>
                    ))}
                  </select>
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
                    disabled={!project || isRunning || submitting || !promptDraft.trim()}
                    className="pf-btn-primary px-3 py-1.5 disabled:opacity-40 text-xs font-medium flex items-center gap-1.5 whitespace-nowrap cursor-pointer disabled:cursor-not-allowed"
                    style={{
                      borderRadius: isFloating ? '9999px' : isConsole ? '2px' : 'var(--pf-radius-sm)',
                    }}
                  >
                    <Send className="w-3.5 h-3.5 shrink-0" />
                    <span>{hasExistingVersion && genMode === 'revise' ? '应用修改' : '生成'}</span>
                  </button>
                )}
              </div>
            </div>
          </div>
        </div>
      </section>
    </div>
  )
}
