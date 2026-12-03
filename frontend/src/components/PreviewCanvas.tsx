import React, { useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  ArrowRight,
  Download,
  FileUp,
  History,
  Loader2,
  Maximize2,
  Minimize2,
  Monitor,
  MonitorPlay,
  RotateCw,
  ShieldCheck,
  Smartphone,
  Sparkles,
  Tablet,
  Undo2,
  Wrench,
  X,
} from 'lucide-react'
import { api } from '../api'
import {
  VIEWPORT_PRESETS,
  type Project,
  type ProjectVersion,
  type ShellLayout,
  type ViewportSpec,
} from '../types'

interface PreviewCanvasProps {
  project: Project | null
  versions: ProjectVersion[]
  selectedVersion: number | null
  previewHtml: string
  loadingPreview: boolean
  isRunning: boolean
  viewport: ViewportSpec
  shellLayout: ShellLayout
  onViewportChange: (vp: ViewportSpec) => void
  onSelectVersion: (v: number) => void
  onSetBaseline: (v: number) => Promise<void>
  onQuickPrompt: (prompt: string) => void
  onOpenImportHtml: () => void
  onRepairRuntimeError: (errorMsg: string) => void
}

const STARTER_IDEAS = [
  {
    title: '智能研发发布审批工作台',
    tag: '流程审批',
    prompt:
      '设计一个高保真企业级研发发布审批工作台（1440×900 桌面端布局）：左侧深色紧凑导航栏，右侧主内容区顶部为标题、环境状态徽章与「新建发布单」主按钮；上方横向 4 列 KPI 指标卡片（待审批、今日通过率、平均响应耗时、高风险预警，带内联 SVG 趋势微图）；中部为搜索框 + 状态筛选胶囊工具栏；下方为支持多选批量审批的发布表格，点击任意一行从右侧滑出详情抽屉，内含 5 步审批进度条、审批意见输入以及「通过 / 驳回」实时流转与 Toast 反馈。',
  },
  {
    title: 'SaaS 经营驾驶舱数据看板',
    tag: '数据看板',
    prompt:
      '生成一个高保真 SaaS 经营数据驾驶舱（1440×900 桌面端布局）：左侧专业导航，顶部时间范围切换器（今日/本周/本月）联动刷新全部指标与内联 SVG 双折线面积图和柱状图，右侧呈现区域业绩排行进度条与实时告警处置抽屉。',
  },
  {
    title: '电商售后工单调度中心',
    tag: '运营后台',
    prompt:
      '创建一个高保真电商售后工单调度中心原型：包含状态 Tab 切换、优先级与关键词实时过滤、支持多选批量派单的工单列表、点击行滑出的客户沟通与处理时间轴抽屉，以及新建工单弹窗与空状态引导。',
  },
  {
    title: '医疗影像检查工作站原型',
    tag: '专业工具',
    prompt:
      '设计一个极简专业暗色影像检查工作站原型（1440×900）：顶部患者上下文与检查状态栏，左侧序列列表与扫描协议步骤，中间高对比度影像查看区（内联 SVG 模拟扫描视图与窗宽窗位/缩放滑块控制），右侧参数核对与检查操作面板。',
  },
]

function injectRuntimeErrorMonitor(html: string, channel: string): string {
  if (!html) return ''
  const script = `<script>(function(){var ch=${JSON.stringify(channel)};function send(m,l){try{parent.postMessage({channel:ch,type:'proto_runtime_error',message:String(m||'脚本运行异常').slice(0,300),line:Number(l)||0},'*');}catch(_){}}window.addEventListener('error',function(e){send(e.message,e.lineno);});window.addEventListener('unhandledrejection',function(e){var r=e.reason;send(typeof r==='string'?r:(r&&r.message)||'异步操作异常',0);});})();</script>`
  const headMatch = html.match(/<head\b[^>]*>/i)
  if (headMatch && headMatch.index !== undefined) {
    const idx = headMatch.index + headMatch[0].length
    return html.slice(0, idx) + script + html.slice(idx)
  }
  return script + html
}

export const PreviewCanvas: React.FC<PreviewCanvasProps> = ({
  project,
  versions,
  selectedVersion,
  previewHtml,
  loadingPreview,
  isRunning,
  viewport,
  shellLayout,
  onViewportChange,
  onSelectVersion,
  onSetBaseline,
  onQuickPrompt,
  onOpenImportHtml,
  onRepairRuntimeError,
}) => {
  const [resetKey, setResetKey] = useState(0)
  const [fullscreen, setFullscreen] = useState(false)
  const [settingBaseline, setSettingBaseline] = useState(false)
  const [runtimeError, setRuntimeError] = useState<string | null>(null)
  const [stageSize, setStageSize] = useState({ width: 900, height: 620 })
  const stageRef = useRef<HTMLDivElement | null>(null)

  const frameChannel = useMemo(
    () => `pf_${project?.id || 'none'}_${selectedVersion || 0}_${resetKey}_${Math.random().toString(36).slice(2, 8)}`,
    [project?.id, selectedVersion, resetKey],
  )

  const instrumentedHtml = useMemo(
    () => injectRuntimeErrorMonitor(previewHtml, frameChannel),
    [previewHtml, frameChannel],
  )

  useEffect(() => {
    setRuntimeError(null)
  }, [project?.id, selectedVersion, resetKey, previewHtml])

  useEffect(() => {
    const onMessage = (e: MessageEvent) => {
      const data = e.data
      if (data && data.channel === frameChannel && data.type === 'proto_runtime_error') {
        const lineInfo = data.line ? ` (第 ${data.line} 行)` : ''
        setRuntimeError(`${data.message}${lineInfo}`)
      }
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [frameChannel])

  useEffect(() => {
    const el = stageRef.current
    if (!el) return
    const update = () => {
      setStageSize({ width: el.clientWidth, height: el.clientHeight })
    }
    update()
    const obs = new ResizeObserver(update)
    obs.observe(el)
    return () => obs.disconnect()
  }, [fullscreen, shellLayout])

  const pad = fullscreen ? 32 : shellLayout === 'floating-figma' ? 28 : 24
  const availW = Math.max(240, stageSize.width - pad)
  const availH = Math.max(200, stageSize.height - pad)
  const scale = Math.min(availW / viewport.width, availH / viewport.height, 1)
  const scaledW = Math.max(180, Math.round(viewport.width * scale))
  const scaledH = Math.max(160, Math.round(viewport.height * scale))
  const scalePct = Math.round(scale * 100)

  const currentVerObj = versions.find((v) => v.version_num === selectedVersion) || null
  const isViewingOlder =
    project && selectedVersion !== null && selectedVersion !== project.baseline_version

  const handleSetBaseline = async () => {
    if (!selectedVersion) return
    setSettingBaseline(true)
    try {
      await onSetBaseline(selectedVersion)
    } finally {
      setSettingBaseline(false)
    }
  }

  const vpIcons = {
    fluid: Maximize2,
    desktop: Monitor,
    widescreen: MonitorPlay,
    tablet: Tablet,
    mobile: Smartphone,
  } as const

  const isFluid = viewport.id === 'fluid'
  const sortedAscVersions = useMemo(
    () => [...versions].sort((a, b) => a.version_num - b.version_num),
    [versions],
  )

  const versionSelectEl = project && versions.length > 0 && (
    <div
      className="pf-btn flex items-center gap-1.5 px-2 py-1 shrink-0"
      style={{
        borderRadius:
          shellLayout === 'floating-figma'
            ? '9999px'
            : shellLayout === 'clinical-console'
              ? '2px'
              : 'var(--pf-radius-sm)',
      }}
    >
      <History className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--pf-accent)' }} />
      <select
        value={selectedVersion ?? ''}
        onChange={(e) => onSelectVersion(Number(e.target.value))}
        aria-label="切换版本"
        className="bg-transparent text-xs font-mono focus:outline-none cursor-pointer pr-1"
        style={{ color: 'var(--pf-text)' }}
      >
        {versions.map((v) => (
          <option key={v.id} value={v.version_num}>
            V{v.version_num}
            {v.parent_version > 0 ? ` (基于 V${v.parent_version})` : ' (首版)'}
            {v.version_num === project.current_version ? ' · 最新' : ''}
          </option>
        ))}
      </select>
    </div>
  )

  const viewportGroupEl = (compact = false) => (
    <div
      className="pf-seg-track flex items-center p-0.5"
      style={{
        borderRadius:
          shellLayout === 'floating-figma'
            ? '9999px'
            : shellLayout === 'clinical-console'
              ? '2px'
              : 'var(--pf-radius-md)',
      }}
    >
      {VIEWPORT_PRESETS.map((vp) => {
        const Icon = vpIcons[vp.id]
        const active = viewport.id === vp.id
        return (
          <button
            key={vp.id}
            type="button"
            onClick={() => onViewportChange(vp)}
            title={`逻辑画布：${vp.label}`}
            className={`px-2 py-0.5 text-[11px] flex items-center gap-1 whitespace-nowrap transition cursor-pointer ${
              active ? 'pf-seg-active font-medium' : 'pf-seg-idle'
            }`}
            style={{
              borderRadius: shellLayout === 'floating-figma' ? '9999px' : undefined,
            }}
          >
            <Icon className="w-3 h-3 shrink-0" />
            {!compact && <span className="hidden lg:inline">{vp.label.split(' ')[0]}</span>}
          </button>
        )
      })}
    </div>
  )

  const actionButtonsEl = (
    <div className="flex items-center gap-1.5 shrink-0">
      <button
        onClick={() => setResetKey((k) => k + 1)}
        disabled={!previewHtml}
        title="重置交互试玩状态"
        className="pf-btn-ghost h-7 px-2 disabled:opacity-30 flex items-center gap-1 text-[11px] whitespace-nowrap cursor-pointer"
      >
        <RotateCw className="w-3.5 h-3.5" />
      </button>

      <button
        onClick={() => setFullscreen((f) => !f)}
        disabled={!previewHtml}
        title={fullscreen ? '退出全屏演示' : '全屏演示'}
        className="pf-btn h-7 px-2 disabled:opacity-30 flex items-center gap-1 text-[11px] whitespace-nowrap cursor-pointer"
        style={{
          borderRadius:
            shellLayout === 'floating-figma'
              ? '9999px'
              : shellLayout === 'clinical-console'
                ? '2px'
                : 'var(--pf-radius-sm)',
        }}
      >
        {fullscreen ? <Minimize2 className="w-3.5 h-3.5" /> : <Maximize2 className="w-3.5 h-3.5" />}
        <span className="hidden xl:inline">{fullscreen ? '退出' : '演示'}</span>
      </button>

      {project && selectedVersion !== null && (
        <a
          href={api.getExportUrl(project.id, selectedVersion)}
          download
          title="导出统一离线 ZIP 资源包"
          className="pf-btn-primary h-7 px-2.5 text-[11px] font-medium flex items-center gap-1.5 whitespace-nowrap"
          style={{
            borderRadius:
              shellLayout === 'floating-figma'
                ? '9999px'
                : shellLayout === 'clinical-console'
                  ? '2px'
                  : 'var(--pf-radius-sm)',
          }}
        >
          <Download className="w-3.5 h-3.5 shrink-0" />
          <span>导出 ZIP</span>
        </a>
      )}
    </div>
  )

  /* =========================================================================
     Layout-Specific Header Chrome (4 Distinct Structural Compositions!)
     ========================================================================= */
  const renderHeader = () => {
    // A. Figma UI3 Floating Pill Bar — floats cleanly over the canvas!
    if (shellLayout === 'floating-figma') {
      return null // Rendered inside stageBody as a true floating island!
    }

    // B. Vercel v0 / Linear — Ultra-slim single-row browser-like preview bar
    if (shellLayout === 'split-v0') {
      return (
        <div
          className="pf-panel h-10 px-3 border-b flex items-center justify-between gap-2 shrink-0 overflow-x-auto"
          style={{ borderColor: 'var(--pf-border)' }}
        >
          <div className="flex items-center gap-2 shrink-0">
            {versionSelectEl}
            {isViewingOlder && (
              <button
                onClick={handleSetBaseline}
                disabled={isRunning || settingBaseline}
                className="pf-pill-warn px-2 py-0.5 rounded text-[11px] font-medium flex items-center gap-1 whitespace-nowrap cursor-pointer"
              >
                <Undo2 className="w-3 h-3" />
                设为基线
              </button>
            )}
            <span
              className="hidden xl:inline-flex items-center gap-1 text-[10px] font-mono px-2 py-0.5 rounded border"
              style={{
                backgroundColor: 'var(--pf-bg-subtle)',
                borderColor: 'var(--pf-border)',
                color: 'var(--pf-text-muted)',
              }}
            >
              {isFluid ? '100% 自适应' : `${viewport.width}×${viewport.height} (${scalePct}%)`}
            </span>
          </div>
          <div className="flex items-center gap-2 shrink-0">
            {viewportGroupEl(true)}
            {actionButtonsEl}
          </div>
        </div>
      )
    }

    // D. IBM Carbon Editorial — Browser-Style Horizontal Version Tabs at Top!
    if (shellLayout === 'editorial-tabs') {
      return (
        <div
          className="pf-subtle px-3 pt-2 border-b flex items-end justify-between gap-2 shrink-0 overflow-x-auto"
          style={{ borderColor: 'var(--pf-border)' }}
        >
          <div className="flex items-center gap-1 min-w-0">
            {sortedAscVersions.length > 0 ? (
              sortedAscVersions.map((v) => {
                const active = v.version_num === selectedVersion
                const isLatest = project && v.version_num === project.current_version
                return (
                  <button
                    key={v.id}
                    type="button"
                    onClick={() => onSelectVersion(v.version_num)}
                    className="px-3 py-1.5 text-xs font-mono flex items-center gap-1.5 border border-b-0 rounded-t-md transition cursor-pointer whitespace-nowrap"
                    style={
                      active
                        ? {
                            backgroundColor: 'var(--pf-bg-panel)',
                            borderColor: 'var(--pf-border)',
                            color: 'var(--pf-text)',
                            fontWeight: 600,
                            marginBottom: '-1px',
                          }
                        : {
                            backgroundColor: 'transparent',
                            borderColor: 'transparent',
                            color: 'var(--pf-text-muted)',
                          }
                    }
                  >
                    <span>V{v.version_num}</span>
                    {v.parent_version > 0 && (
                      <span className="text-[10px] opacity-65">←V{v.parent_version}</span>
                    )}
                    {isLatest && (
                      <span
                        className="w-1.5 h-1.5 rounded-full"
                        style={{ backgroundColor: 'var(--pf-accent)' }}
                      />
                    )}
                  </button>
                )
              })
            ) : (
              <span className="px-2 pb-1.5 text-xs" style={{ color: 'var(--pf-text-muted)' }}>
                原型预览标签区
              </span>
            )}
            {isViewingOlder && (
              <button
                onClick={handleSetBaseline}
                disabled={isRunning || settingBaseline}
                className="pf-pill-warn ml-2 mb-1 px-2 py-0.5 rounded text-[10px] font-medium flex items-center gap-1 cursor-pointer whitespace-nowrap"
              >
                <Undo2 className="w-3 h-3" />
                设 V{selectedVersion} 为基线
              </button>
            )}
          </div>

          <div className="flex items-center gap-2 pb-1.5 shrink-0">
            {viewportGroupEl(true)}
            {actionButtonsEl}
          </div>
        </div>
      )
    }

    // C. Siemens iX Clinical Console — Crisp 2px Instrument Header
    return (
      <div
        className="pf-panel h-10 px-3 border-b flex items-center justify-between gap-2 shrink-0 overflow-x-auto"
        style={{ borderColor: 'var(--pf-border)' }}
      >
        <div className="flex items-center gap-2 shrink-0">
          <span
            className="text-[10px] font-mono uppercase tracking-wider px-1.5 py-0.5 rounded-[2px] border"
            style={{
              backgroundColor: 'var(--pf-accent-soft)',
              borderColor: 'var(--pf-accent-border)',
              color: 'var(--pf-accent-text)',
            }}
          >
            VIEWPORT
          </span>
          {viewportGroupEl(false)}
          <span
            className="hidden xl:inline font-mono tabular-nums text-[10px]"
            style={{ color: 'var(--pf-text-muted)' }}
          >
            {isFluid ? 'FLUID 100%' : `${viewport.width}×${viewport.height} · ${scalePct}%`}
          </span>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          {isViewingOlder && (
            <button
              onClick={handleSetBaseline}
              disabled={isRunning || settingBaseline}
              className="pf-pill-warn px-2 py-0.5 rounded-[2px] text-[10px] font-mono flex items-center gap-1 cursor-pointer whitespace-nowrap"
            >
              <Undo2 className="w-3 h-3" />
              SET BASELINE V{selectedVersion}
            </button>
          )}
          {actionButtonsEl}
        </div>
      </div>
    )
  }

  const stageBody = (
    <div
      ref={stageRef}
      className={`flex-1 canvas-dot-grid relative overflow-hidden flex items-center justify-center ${
        shellLayout === 'floating-figma' ? 'pt-14 pb-3.5 px-3.5' : 'p-3.5'
      }`}
    >
      {/* A. Figma UI3 Floating Centered Pill Toolbar */}
      {shellLayout === 'floating-figma' && (
        <div className="pf-popover absolute top-2.5 left-1/2 -translate-x-1/2 z-20 px-2 py-1 rounded-full flex items-center gap-1.5 w-max max-w-[calc(100%-16px)]">
          {versionSelectEl}
          {isViewingOlder && (
            <button
              onClick={handleSetBaseline}
              disabled={isRunning || settingBaseline}
              className="pf-pill-warn px-2 py-0.5 rounded-full text-[10px] font-medium flex items-center gap-1 whitespace-nowrap cursor-pointer shrink-0"
            >
              <Undo2 className="w-3 h-3" />
              设基线
            </button>
          )}
          <span className="h-3.5 w-px shrink-0" style={{ backgroundColor: 'var(--pf-border)' }} />
          {viewportGroupEl(true)}
          <span className="h-3.5 w-px shrink-0" style={{ backgroundColor: 'var(--pf-border)' }} />
          {actionButtonsEl}
        </div>
      )}

      {/* Non-blocking live generation pill */}
      {isRunning && (
        <div
          className={`pf-popover pointer-events-none absolute left-1/2 -translate-x-1/2 z-20 max-w-[92%] px-4 py-1.5 rounded-full flex items-center gap-2 text-xs whitespace-nowrap ${
            shellLayout === 'floating-figma' ? 'top-14' : 'top-3.5'
          }`}
        >
          <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" style={{ color: 'var(--pf-accent)' }} />
          <span className="truncate">AI 正在安全工作区生成新版本，校验通过后自动刷新画布...</span>
        </div>
      )}

      {/* Runtime JS Error Capture Banner */}
      {runtimeError && previewHtml && (
        <div className="pf-pill-warn absolute bottom-4 left-1/2 -translate-x-1/2 z-20 w-[min(620px,92%)] rounded-xl px-3.5 py-2.5 shadow-xl flex items-center justify-between gap-3">
          <div className="flex items-center gap-2.5 min-w-0">
            <AlertTriangle className="w-4 h-4 shrink-0" />
            <div className="min-w-0">
              <div className="text-xs font-medium">预览运行时检测到脚本异常</div>
              <div className="text-[11px] font-mono opacity-85 truncate">{runtimeError}</div>
            </div>
          </div>
          <div className="flex items-center gap-1.5 shrink-0">
            <button
              type="button"
              disabled={isRunning}
              onClick={() => onRepairRuntimeError(runtimeError)}
              className="pf-btn-primary px-2.5 py-1 text-[11px] font-semibold flex items-center gap-1 whitespace-nowrap disabled:opacity-40 cursor-pointer"
            >
              <Wrench className="w-3 h-3" />
              一键让 AI 修复
            </button>
            <button
              type="button"
              onClick={() => setRuntimeError(null)}
              className="pf-btn-ghost p-1 cursor-pointer"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      )}

      {!project ? (
        <div className="text-center space-y-3 max-w-md">
          <div
            className="w-12 h-12 rounded-2xl border flex items-center justify-center mx-auto"
            style={{
              backgroundColor: 'var(--pf-accent-soft)',
              borderColor: 'var(--pf-accent-border)',
              color: 'var(--pf-accent-text)',
            }}
          >
            <Sparkles className="w-6 h-6" />
          </div>
          <h3 className="text-base font-semibold" style={{ color: 'var(--pf-text)' }}>
            选择或新建一个原型项目
          </h3>
          <p className="text-xs leading-relaxed" style={{ color: 'var(--pf-text-muted)' }}>
            支持多项目持久化隔离、线性版本快照与并发并行生成；也可直接导入已有单文件 HTML 继续迭代。
          </p>
        </div>
      ) : loadingPreview ? (
        <div className="flex flex-col items-center gap-3" style={{ color: 'var(--pf-text-muted)' }}>
          <Loader2 className="w-6 h-6 animate-spin" style={{ color: 'var(--pf-accent)' }} />
          <span className="text-xs">正在加载安全沙箱预览...</span>
        </div>
      ) : previewHtml ? (
        isFluid ? (
          <div
            className="pf-stage-frame w-full h-full overflow-hidden bg-white"
            style={{
              borderRadius: shellLayout === 'clinical-console' ? '3px' : 'var(--pf-radius-lg)',
            }}
          >
            <iframe
              key={`${project.id}-${selectedVersion}-${resetKey}`}
              title={`Prototype V${selectedVersion}`}
              sandbox="allow-scripts allow-forms"
              srcDoc={instrumentedHtml}
              className="w-full h-full border-0 bg-white block"
            />
          </div>
        ) : (
          <div
            style={{
              width: `${scaledW}px`,
              height: `${scaledH}px`,
              borderRadius: shellLayout === 'clinical-console' ? '3px' : 'var(--pf-radius-lg)',
            }}
            className="pf-stage-frame relative overflow-hidden bg-white shrink-0 transition-[width,height] duration-200"
          >
            <iframe
              key={`${project.id}-${selectedVersion}-${resetKey}`}
              title={`Prototype V${selectedVersion}`}
              sandbox="allow-scripts allow-forms"
              srcDoc={instrumentedHtml}
              style={{
                width: `${viewport.width}px`,
                height: `${viewport.height}px`,
                transform: `scale(${scale})`,
                transformOrigin: '0 0',
              }}
              className="absolute top-0 left-0 border-0 bg-white block"
            />
          </div>
        )
      ) : (
        <div className="w-full max-w-2xl mx-auto space-y-5 py-4 overflow-y-auto max-h-full px-2">
          <div className="text-center space-y-2.5">
            <div className="pf-btn-accent-soft inline-flex items-center gap-2 px-3 py-1 rounded-full text-xs">
              <Sparkles className="w-3.5 h-3.5" />
              项目「{project.name}」已就绪 · 逻辑画布 {viewport.width}×{viewport.height}
            </div>
            <h2 className="text-2xl font-semibold tracking-tight" style={{ color: 'var(--pf-text)' }}>
              让想法瞬间成为高保真可操作界面
            </h2>
            <p className="text-xs max-w-lg mx-auto leading-relaxed" style={{ color: 'var(--pf-text-muted)' }}>
              描述业务需求并可挂载「共享图元」，或直接导入已有单文件 HTML 立即开始 AI 迭代。
            </p>
            <div className="pt-1 flex items-center justify-center gap-2.5">
              <button
                type="button"
                disabled={isRunning}
                onClick={onOpenImportHtml}
                className="pf-btn px-3.5 py-2 text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-40"
              >
                <FileUp className="w-3.5 h-3.5" style={{ color: 'var(--pf-accent)' }} />
                导入已有 HTML 继续改
              </button>
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            {STARTER_IDEAS.map((idea) => (
              <button
                key={idea.title}
                onClick={() => onQuickPrompt(idea.prompt)}
                disabled={isRunning}
                className="pf-card-interactive text-left p-4 group cursor-pointer disabled:opacity-40"
              >
                <div className="flex items-center justify-between gap-2 mb-1.5">
                  <span className="text-sm font-medium truncate" style={{ color: 'var(--pf-text)' }}>
                    {idea.title}
                  </span>
                  <span className="pf-btn-accent-soft text-[10px] px-2 py-0.5 rounded-full whitespace-nowrap shrink-0">
                    {idea.tag}
                  </span>
                </div>
                <p className="text-xs line-clamp-2 leading-relaxed" style={{ color: 'var(--pf-text-muted)' }}>
                  {idea.prompt}
                </p>
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  )

  /* =========================================================================
     Layout-Specific Footer (Clinical Console gets Horizontal Version Strip!)
     ========================================================================= */
  const renderFooter = () => {
    if (shellLayout === 'clinical-console') {
      return (
        <footer
          className="pf-panel h-10 px-3 border-t flex items-center justify-between gap-3 shrink-0 overflow-x-auto"
          style={{ borderColor: 'var(--pf-border)' }}
        >
          <div className="flex items-center gap-1.5 shrink-0">
            <span className="text-[10px] font-mono uppercase tracking-wider mr-1" style={{ color: 'var(--pf-text-muted)' }}>
              VERSIONS
            </span>
            {sortedAscVersions.length === 0 ? (
              <span className="text-[11px] font-mono" style={{ color: 'var(--pf-text-muted)' }}>
                NO SNAPSHOTS
              </span>
            ) : (
              sortedAscVersions.map((v, idx) => {
                const active = v.version_num === selectedVersion
                const isLatest = project && v.version_num === project.current_version
                return (
                  <React.Fragment key={v.id}>
                    {idx > 0 && (
                      <ArrowRight className="w-3 h-3 shrink-0" style={{ color: 'var(--pf-text-muted)' }} />
                    )}
                    <button
                      type="button"
                      onClick={() => onSelectVersion(v.version_num)}
                      className={`px-2 py-1 text-[11px] font-mono rounded-[2px] border flex items-center gap-1.5 cursor-pointer whitespace-nowrap transition ${
                        active ? 'pf-btn-accent-soft font-semibold' : 'pf-btn'
                      }`}
                    >
                      <span>V{v.version_num}</span>
                      {v.parent_version > 0 && (
                        <span className="text-[9px] opacity-70">({`←V${v.parent_version}`})</span>
                      )}
                      {isLatest && (
                        <span
                          className="w-1.5 h-1.5 rounded-full"
                          style={{ backgroundColor: 'var(--pf-success-text)' }}
                        />
                      )}
                    </button>
                  </React.Fragment>
                )
              })
            )}
          </div>
          <div className="flex items-center gap-2 shrink-0 text-[10px] font-mono" style={{ color: 'var(--pf-text-muted)' }}>
            <ShieldCheck className="w-3 h-3" style={{ color: 'var(--pf-success-text)' }} />
            <span>OFFLINE SINGLE-FILE</span>
          </div>
        </footer>
      )
    }

    if (shellLayout === 'floating-figma') {
      return null // Pure full-bleed canvas!
    }

    return (
      <footer
        className="pf-subtle h-7 px-3.5 border-t flex items-center justify-between gap-3 text-[10px] shrink-0"
        style={{ borderColor: 'var(--pf-border)', color: 'var(--pf-text-muted)' }}
      >
        <span className="truncate">
          {currentVerObj
            ? `V${currentVerObj.version_num} · ${currentVerObj.prompt_summary || '交互原型快照'}`
            : '等待生成或导入已有 HTML · 所有产物经零外链校验门禁'}
        </span>
        <span className="shrink-0 font-mono">
          {currentVerObj?.has_external_assets
            ? `内嵌 ${currentVerObj.referenced_hashes.length} 个图元资产`
            : '100% 离线单文件'}
        </span>
      </footer>
    )
  }

  if (fullscreen) {
    return (
      <div className="pf-app fixed inset-0 z-50 flex flex-col">
        {renderHeader()}
        {stageBody}
        {renderFooter()}
      </div>
    )
  }

  return (
    <section
      className={`h-full flex flex-col min-w-0 ${
        shellLayout === 'floating-figma' ? 'bg-transparent' : 'pf-app'
      }`}
    >
      {renderHeader()}
      {stageBody}
      {renderFooter()}
    </section>
  )
}
