import React, { useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  BoxSelect,
  Check,
  Download,
  FileText,
  FileUp,
  History,
  Loader2,
  Maximize2,
  Minimize2,
  Monitor,
  MonitorPlay,
  MousePointer2,
  Move,
  RotateCw,
  ShieldCheck,
  Smartphone,
  Sparkles,
  Tablet,
  Undo2,
  Wrench,
  X,
  ChevronsDownUp,
  ChevronsUpDown,
  GripHorizontal,
} from 'lucide-react'
import { api } from '../api'
import {
  VIEWPORT_PRESETS,
  type ImportHtmlOut,
  type Project,
  type ProjectPage,
  type ProjectVersion,
  type SelectedCanvasTarget,
  type ShellLayout,
  type ViewportSpec,
  type VisualPatchOp,
} from '../types'
import { buildVisualEditProbeScript } from '../utils/visualEditBridge'

interface PreviewCanvasProps {
  project: Project | null
  activePage?: ProjectPage | null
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
  onVisualPatched?: (res: ImportHtmlOut) => Promise<void> | void
  onSelectedTargetsChange?: (targets: SelectedCanvasTarget[]) => void
  onGenerateSfsFromSelection?: (targets: SelectedCanvasTarget[]) => void
  deselectTargetSignal?: { pf_id: string; seq: number } | null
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
  const errScript = `<script>(function(){var ch=${JSON.stringify(channel)};function send(m,l){try{parent.postMessage({channel:ch,type:'proto_runtime_error',message:String(m||'脚本运行异常').slice(0,300),line:Number(l)||0},'*');}catch(_){}}window.addEventListener('error',function(e){send(e.message,e.lineno);});window.addEventListener('unhandledrejection',function(e){var r=e.reason;send(typeof r==='string'?r:(r&&r.message)||'异步操作异常',0);});})();</script>`
  const veScript = buildVisualEditProbeScript(channel)
  let out = html
  const headMatch = out.match(/<head\b[^>]*>/i)
  if (headMatch && headMatch.index !== undefined) {
    const idx = headMatch.index + headMatch[0].length
    out = out.slice(0, idx) + errScript + out.slice(idx)
  } else {
    out = errScript + out
  }
  const bodyClose = out.lastIndexOf('</body>')
  if (bodyClose !== -1) {
    out = out.slice(0, bodyClose) + veScript + out.slice(bodyClose)
  } else {
    out = out + veScript
  }
  return out
}

interface SelectedVisualElement {
  pf_id: string
  component_name?: string
  tag: string
  width: number
  height: number
  x?: number
  y?: number
  dx: number
  dy: number
  canMovePrev: boolean
  canMoveNext: boolean
  textPreview: string
  /** snake_case to match visualEditBridge serializeEl() payload keys verbatim */
  outer_html?: string
  data_action?: string
}

export const PreviewCanvas: React.FC<PreviewCanvasProps> = ({
  project,
  activePage,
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
  onVisualPatched,
  onSelectedTargetsChange,
  onGenerateSfsFromSelection,
  deselectTargetSignal,
}) => {
  const [resetKey, setResetKey] = useState(0)
  const [fullscreen, setFullscreen] = useState(false)
  const [settingBaseline, setSettingBaseline] = useState(false)
  const [runtimeError, setRuntimeError] = useState<string | null>(null)
  const [stageSize, setStageSize] = useState({ width: 900, height: 620 })
  const stageRef = useRef<HTMLDivElement | null>(null)
  const iframeRef = useRef<HTMLIFrameElement | null>(null)

  // Route-B Figma-style Visual Edit State
  const [visualEditMode, setVisualEditMode] = useState(false)
  // Floating inspector bar: draggable position + 3-level density (compact/normal/expanded).
  const [veBarPos, setVeBarPos] = useState<{ x: number; y: number } | null>(null)
  const [veBarScale, setVeBarScale] = useState<0.85 | 1 | 1.15>(() => {
    const saved = Number(localStorage.getItem('pf_ve_bar_scale'))
    return saved === 0.85 || saved === 1.15 ? (saved as 0.85 | 1 | 1.15) : 1
  })
  const veBarRef = useRef<HTMLDivElement | null>(null)
  const veBarDragRef = useRef<{ startX: number; startY: number; origX: number; origY: number } | null>(null)

  // Restore last floating position (clamped into the stage) once edit mode turns on.
  useEffect(() => {
    if (!visualEditMode) {
      setVeBarPos(null)
      return
    }
    const stage = stageRef.current
    if (!stage) return
    try {
      const saved = JSON.parse(localStorage.getItem('pf_ve_bar_pos') || 'null') as { x: number; y: number } | null
      if (saved && Number.isFinite(saved.x) && Number.isFinite(saved.y)) {
        const sr = stage.getBoundingClientRect()
        setVeBarPos({
          x: Math.max(8, Math.min(saved.x, sr.width - 240)),
          y: Math.max(8, Math.min(saved.y, sr.height - 80)),
        })
      }
    } catch {
      // ignore malformed saved position
    }
  }, [visualEditMode])

  const onVeBarDragStart = (e: React.MouseEvent) => {
    const stage = stageRef.current
    const bar = veBarRef.current
    if (!stage || !bar) return
    e.preventDefault()
    const sr = stage.getBoundingClientRect()
    const br = bar.getBoundingClientRect()
    const cur = veBarPos ?? {
      x: br.left - sr.left,
      y: br.top - sr.top,
    }
    veBarDragRef.current = { startX: e.clientX, startY: e.clientY, origX: cur.x, origY: cur.y }
    const onMove = (ev: MouseEvent) => {
      const d = veBarDragRef.current
      if (!d) return
      const nx = Math.max(4, Math.min(d.origX + (ev.clientX - d.startX), sr.width - 160))
      const ny = Math.max(4, Math.min(d.origY + (ev.clientY - d.startY), sr.height - 44))
      setVeBarPos({ x: nx, y: ny })
    }
    const onUp = () => {
      veBarDragRef.current = null
      window.removeEventListener('mousemove', onMove)
      window.removeEventListener('mouseup', onUp)
      setVeBarPos((p) => {
        if (p) localStorage.setItem('pf_ve_bar_pos', JSON.stringify({ x: Math.round(p.x), y: Math.round(p.y) }))
        return p
      })
    }
    window.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup', onUp)
  }

  const changeVeBarScale = (next: 0.85 | 1 | 1.15) => {
    setVeBarScale(next)
    localStorage.setItem('pf_ve_bar_scale', String(next))
  }
  const [veTool, setVeTool] = useState<'select' | 'marquee'>('select')
  const [selectedEl, setSelectedEl] = useState<SelectedVisualElement | null>(null)
  const [selectedList, setSelectedList] = useState<SelectedVisualElement[]>([])
  const [pendingPatches, setPendingPatches] = useState<VisualPatchOp[]>([])
  const [savingPatches, setSavingPatches] = useState(false)
  const [visualEditError, setVisualEditError] = useState<string | null>(null)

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
    setSelectedEl(null)
    setSelectedList([])
    onSelectedTargetsChange?.([])
    setPendingPatches([])
    setVisualEditError(null)
  }, [project?.id, selectedVersion, resetKey, previewHtml])

  // Sync visual edit mode toggle into iframe probe
  useEffect(() => {
    const win = iframeRef.current?.contentWindow
    if (win) {
      win.postMessage({ channel: frameChannel, type: 've_set_mode', enabled: visualEditMode }, '*')
      win.postMessage({ channel: frameChannel, type: 've_set_tool', tool: veTool }, '*')
    }
    if (!visualEditMode) {
      setSelectedEl(null)
      setSelectedList([])
      onSelectedTargetsChange?.([])
    }
  }, [visualEditMode, veTool, frameChannel])

  // Sync external chip removal ("×" in chat composer) back into iframe selection
  useEffect(() => {
    if (!deselectTargetSignal) return
    const win = iframeRef.current?.contentWindow
    if (!win) return
    if (deselectTargetSignal.pf_id === '__ALL__') {
      win.postMessage({ channel: frameChannel, type: 've_clear_selection' }, '*')
    } else {
      win.postMessage({ channel: frameChannel, type: 've_deselect_id', pf_id: deselectTargetSignal.pf_id }, '*')
    }
  }, [deselectTargetSignal, frameChannel])

  useEffect(() => {
    const onMessage = (e: MessageEvent) => {
      const data = e.data
      if (!data || data.channel !== frameChannel) return
      if (data.type === 'proto_runtime_error') {
        const lineInfo = data.line ? ` (第 ${data.line} 行)` : ''
        setRuntimeError(`${data.message}${lineInfo}`)
      } else if (data.type === 've_ready') {
        const win = iframeRef.current?.contentWindow
        if (win) {
          win.postMessage({ channel: frameChannel, type: 've_set_mode', enabled: visualEditMode }, '*')
          win.postMessage({ channel: frameChannel, type: 've_set_tool', tool: veTool }, '*')
        }
      } else if (data.type === 've_select') {
        setSelectedEl(data.selected || null)
        const list: SelectedVisualElement[] = Array.isArray(data.selectedList)
          ? data.selectedList
          : data.selected
            ? [data.selected]
            : []
        setSelectedList(list)
        onSelectedTargetsChange?.(
          list.map((item) => ({
            pf_id: item.pf_id,
            component_name: item.component_name || `${item.tag} #${item.pf_id}`,
            tag: item.tag,
            width: item.width,
            height: item.height,
            x: item.x ?? 0,
            y: item.y ?? 0,
            text_preview: item.textPreview || '',
            outer_html: item.outer_html || '',
            data_action: item.data_action || '',
          })),
        )
        if (Array.isArray(data.patches)) {
          setPendingPatches(data.patches)
        }
      }
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [frameChannel, onSelectedTargetsChange, visualEditMode, veTool])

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
    (activePage || project) && selectedVersion !== null && selectedVersion !== (activePage?.baseline_version ?? project?.baseline_version)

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
            {v.version_num === (activePage?.current_version ?? project.current_version) ? ' · 最新' : ''}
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

  const handleSaveVisualPatches = async () => {
    if (!project || selectedVersion === null || pendingPatches.length === 0 || savingPatches) return
    setSavingPatches(true)
    setVisualEditError(null)
    try {
      const res = activePage
        ? await api.applyPageVisualPatch(activePage.id, selectedVersion, pendingPatches)
        : await api.applyVisualPatch(project.id, selectedVersion, pendingPatches)
      setVisualEditMode(false)
      setPendingPatches([])
      setSelectedEl(null)
      await onVisualPatched?.(res)
    } catch (err) {
      setVisualEditError(err instanceof Error ? err.message : '保存可视化微调失败')
    } finally {
      setSavingPatches(false)
    }
  }

  const sendVeCommand = (type: string, extra?: Record<string, unknown>) => {
    iframeRef.current?.contentWindow?.postMessage({ channel: frameChannel, type, ...(extra || {}) }, '*')
  }

  const actionButtonsEl = (
    <div className="flex items-center gap-1.5 shrink-0">
      <div
        className="pf-seg-track h-7 p-0.5 flex items-center gap-0.5 shrink-0"
        style={{
          borderRadius:
            shellLayout === 'floating-figma'
              ? '9999px'
              : shellLayout === 'clinical-console'
                ? '2px'
                : 'var(--pf-radius-sm)',
        }}
        title="原地切换演示交互与可视化编辑模式（不刷新画布，保留当前弹窗与表单状态）"
      >
        <button
          type="button"
          onClick={() => setVisualEditMode(false)}
          disabled={!previewHtml || isRunning}
          className={`h-6 px-2 text-[11px] flex items-center gap-1 whitespace-nowrap transition cursor-pointer disabled:opacity-30 ${
            !visualEditMode ? 'pf-seg-active font-medium' : 'pf-seg-idle'
          }`}
          style={{
            borderRadius:
              shellLayout === 'floating-figma'
                ? '9999px'
                : shellLayout === 'clinical-console'
                  ? '2px'
                  : 'var(--pf-radius-sm)',
          }}
        >
          <MonitorPlay className="w-3 h-3 shrink-0" />
          <span>演示模式</span>
        </button>
        <button
          type="button"
          onClick={() => setVisualEditMode(true)}
          disabled={!previewHtml || isRunning}
          className={`h-6 px-2 text-[11px] flex items-center gap-1 whitespace-nowrap transition cursor-pointer disabled:opacity-30 ${
            visualEditMode ? 'pf-seg-active font-medium' : 'pf-seg-idle'
          }`}
          style={{
            borderRadius:
              shellLayout === 'floating-figma'
                ? '9999px'
                : shellLayout === 'clinical-console'
                  ? '2px'
                  : 'var(--pf-radius-sm)',
          }}
        >
          <Move className="w-3 h-3 shrink-0" style={{ color: visualEditMode ? 'var(--pf-accent)' : undefined }} />
          <span>编辑模式</span>
          {pendingPatches.length > 0 && (
            <span className="px-1 py-0.2 rounded-full text-[9px] font-mono bg-[var(--pf-accent)] text-white">
              {pendingPatches.length}
            </span>
          )}
        </button>
      </div>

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
          href={activePage ? api.getPageExportUrl(activePage.id, selectedVersion) : api.getExportUrl(project.id, selectedVersion)}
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
                const isLatest = Boolean(activePage || project) && v.version_num === (activePage?.current_version ?? project?.current_version)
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

      {/* Route-B Floating Figma Visual-Edit Inspector Bar */}
      {visualEditMode && previewHtml && (
        <div
          ref={veBarRef}
          className={`pf-popover z-30 px-3 py-2 rounded-xl flex flex-wrap items-center gap-2 text-[11px] shadow-2xl ${
            veBarPos ? 'absolute' : 'absolute bottom-3.5 left-1/2 -translate-x-1/2'
          } ${veBarScale !== 1 ? 'origin-bottom' : ''}`}
          style={
            veBarPos
              ? { left: veBarPos.x, top: veBarPos.y, transform: `scale(${veBarScale})`, maxWidth: '96%' }
              : { maxWidth: '96%', transform: `translateX(-50%) scale(${veBarScale})`, transformOrigin: 'bottom center' }
          }
        >
          {/* Drag handle + density controls */}
          <div
            onMouseDown={onVeBarDragStart}
            title="按住拖动此工具条；松手后位置自动记忆"
            className="flex items-center gap-0.5 pl-0.5 pr-1 cursor-move select-none shrink-0"
          >
            <GripHorizontal className="w-3.5 h-3.5" style={{ color: 'var(--pf-text-muted)' }} />
          </div>
          <div className="flex items-center gap-0.5 shrink-0">
            <button
              type="button"
              onClick={() => changeVeBarScale(veBarScale === 0.85 ? 1 : 0.85)}
              disabled={veBarScale === 0.85}
              title={veBarScale === 0.85 ? '已是最小' : '缩小工具条'}
              className="pf-btn-ghost p-0.5 cursor-pointer disabled:opacity-30"
            >
              <ChevronsDownUp className="w-3 h-3" />
            </button>
            <button
              type="button"
              onClick={() => changeVeBarScale(veBarScale === 1.15 ? 1 : 1.15)}
              disabled={veBarScale === 1.15}
              title={veBarScale === 1.15 ? '已是最大' : '放大工具条'}
              className="pf-btn-ghost p-0.5 cursor-pointer disabled:opacity-30"
            >
              <ChevronsUpDown className="w-3 h-3" />
            </button>
          </div>

          <div className="pf-seg-track flex items-center p-0.5 rounded-lg">
            <button
              type="button"
              onClick={() => setVeTool('select')}
              title="按图元单位点选/拖拽（Ctrl+左键多选，Alt+点击下钻子元素）"
              className={`px-2 py-0.5 text-[10px] rounded flex items-center gap-1 cursor-pointer ${
                veTool === 'select' ? 'pf-seg-active font-medium' : 'pf-seg-idle'
              }`}
            >
              <MousePointer2 className="w-3 h-3" />
              点选/拖拽
            </button>
            <button
              type="button"
              onClick={() => setVeTool('marquee')}
              title="像 PPT 一样鼠标拉框，一次选中区域内所有图元"
              className={`px-2 py-0.5 text-[10px] rounded flex items-center gap-1 cursor-pointer ${
                veTool === 'marquee' ? 'pf-seg-active font-medium' : 'pf-seg-idle'
              }`}
            >
              <BoxSelect className="w-3 h-3" />
              PPT 框选
            </button>
          </div>

          {selectedList.length > 1 ? (
            <>
              <span className="font-medium text-[11px] px-2 py-0.5 rounded border" style={{ borderColor: 'var(--pf-accent)', color: 'var(--pf-accent)' }}>
                已选 {selectedList.length} 个图元（可一起拖拽 · 已同步至对话框上方）
              </span>
              <button
                type="button"
                onClick={() => sendVeCommand('ve_reset_selected')}
                title="还原当前选中的所有图元位置"
                className="pf-btn-ghost px-1.5 py-0.5 text-[10px] cursor-pointer"
              >
                全部复位
              </button>
              <button
                type="button"
                onClick={() => sendVeCommand('ve_clear_selection')}
                className="pf-btn-ghost px-1.5 py-0.5 text-[10px] cursor-pointer"
              >
                清空选择
              </button>
            </>
          ) : selectedEl ? (
            <>
              <span className="font-mono text-[10px] px-1.5 py-0.5 rounded border max-w-[260px] truncate" style={{ borderColor: 'var(--pf-border)', color: 'var(--pf-text)' }}>
                {selectedEl.component_name || `<${selectedEl.tag}> #${selectedEl.pf_id}`} · {selectedEl.width}×{selectedEl.height}
                {(selectedEl.dx !== 0 || selectedEl.dy !== 0) ? ` · Δ(${selectedEl.dx},${selectedEl.dy})` : ''}
              </span>
              <button
                type="button"
                disabled={!selectedEl.canMovePrev}
                onClick={() => sendVeCommand('ve_reorder', { delta: -1 })}
                title="在 Flex/Grid 同级容器中前移一位"
                className="pf-btn px-1.5 py-0.5 text-[10px] disabled:opacity-35 flex items-center gap-0.5 cursor-pointer"
              >
                <ArrowLeft className="w-3 h-3" />
                前移
              </button>
              <button
                type="button"
                disabled={!selectedEl.canMoveNext}
                onClick={() => sendVeCommand('ve_reorder', { delta: 1 })}
                title="在 Flex/Grid 同级容器中后移一位"
                className="pf-btn px-1.5 py-0.5 text-[10px] disabled:opacity-35 flex items-center gap-0.5 cursor-pointer"
              >
                后移
                <ArrowRight className="w-3 h-3" />
              </button>
              <button
                type="button"
                onClick={() => sendVeCommand('ve_reset_selected')}
                title="还原当前选中控件的位置与尺寸"
                className="pf-btn-ghost px-1.5 py-0.5 text-[10px] cursor-pointer"
              >
                复位此项
              </button>
            </>
          ) : (
            <span style={{ color: 'var(--pf-text-muted)' }}>
              点击选中图元 · Ctrl+左键多选 · 切「PPT 框选」或拖空白处拉框多选 · 选中后自动带入对话框
            </span>
          )}

          {visualEditError && (
            <span className="pf-pill-danger px-2 py-0.5 rounded text-[10px]">{visualEditError}</span>
          )}

          <div className="flex items-center gap-1.5 ml-auto">
            {pendingPatches.length > 0 && (
              <button
                type="button"
                onClick={() => {
                  setResetKey((k) => k + 1)
                  setPendingPatches([])
                  setSelectedEl(null)
                }}
                className="pf-btn px-2 py-1 text-[11px] cursor-pointer"
              >
                放弃 ({pendingPatches.length})
              </button>
            )}
            <button
              type="button"
              disabled={selectedList.length === 0 || !onGenerateSfsFromSelection}
              onClick={() => {
                if (!onGenerateSfsFromSelection || selectedList.length === 0) return
                onGenerateSfsFromSelection(
                  selectedList.map((item) => ({
                    pf_id: item.pf_id,
                    component_name: item.component_name || `${item.tag} #${item.pf_id}`,
                    tag: item.tag,
                    width: item.width,
                    height: item.height,
                    x: item.x ?? 0,
                    y: item.y ?? 0,
                    text_preview: item.textPreview || '',
                    outer_html: item.outer_html || '',
                    data_action: item.data_action || '',
                  })),
                )
              }}
              title="为选中的组件生成组件级 SFS 文档（沿用正式 SFS 章节结构）"
              className="pf-btn px-2.5 py-1 text-[11px] font-medium flex items-center gap-1 disabled:opacity-40 cursor-pointer whitespace-nowrap"
            >
              <FileText className="w-3.5 h-3.5" style={{ color: 'var(--pf-accent)' }} />
              生成 SFS ({selectedList.length})
            </button>
            <button
              type="button"
              disabled={pendingPatches.length === 0 || savingPatches}
              onClick={handleSaveVisualPatches}
              className="pf-btn-primary px-2.5 py-1 text-[11px] font-medium flex items-center gap-1 disabled:opacity-40 cursor-pointer whitespace-nowrap"
            >
              {savingPatches ? <Loader2 className="w-3 h-3 animate-spin" /> : <Check className="w-3 h-3" />}
              保存微调为新版本 ({pendingPatches.length})
            </button>
          </div>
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
              ref={iframeRef}
              key={`${project.id}-${selectedVersion}-${resetKey}`}
              title={`Prototype V${selectedVersion}`}
              sandbox="allow-scripts allow-forms"
              srcDoc={instrumentedHtml}
              onLoad={() => {
                const win = iframeRef.current?.contentWindow
                if (win && visualEditMode) {
                  win.postMessage({ channel: frameChannel, type: 've_set_mode', enabled: true }, '*')
                  win.postMessage({ channel: frameChannel, type: 've_set_tool', tool: veTool }, '*')
                }
              }}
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
              ref={iframeRef}
              key={`${project.id}-${selectedVersion}-${resetKey}`}
              title={`Prototype V${selectedVersion}`}
              sandbox="allow-scripts allow-forms"
              srcDoc={instrumentedHtml}
              onLoad={() => {
                const win = iframeRef.current?.contentWindow
                if (win && visualEditMode) {
                  win.postMessage({ channel: frameChannel, type: 've_set_mode', enabled: true }, '*')
                  win.postMessage({ channel: frameChannel, type: 've_set_tool', tool: veTool }, '*')
                }
              }}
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
                const isLatest = Boolean(activePage || project) && v.version_num === (activePage?.current_version ?? project?.current_version)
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
