import React, { useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  Check,
  Crosshair,
  FileCode2,
  Link2,
  Loader2,
  Maximize2,
  RefreshCw,
} from 'lucide-react'
import { api } from '../../api'
import type {
  AssemblyAvailableSource,
  AssemblyPickedRef,
  AssemblySourceSnapshot,
  ViewportSpec,
} from '../../types'
import { buildVisualEditProbeScript } from '../../utils/visualEditBridge'

interface AssemblyCanvasProps {
  sessionId: string | null
  availableSources: AssemblyAvailableSource[]
  frozenSnapshots: AssemblySourceSnapshot[]
  focusedInstanceId: string | null
  pickedRefs: AssemblyPickedRef[]
  pingSignal: { sourceInstanceId: string; pfId: string; seq: number } | null
  viewport: ViewportSpec
  busy: boolean
  onSelectFocusedInstance: (instanceId: string) => void
  onToggleSourcePage: (pageId: string) => Promise<void>
  onRefreshSnapshots: () => Promise<void>
  onPickElement: (ref: AssemblyPickedRef) => void
}

function injectReadonlyPickBridge(html: string, channel: string): string {
  if (!html) return ''
  const veScript = buildVisualEditProbeScript(channel)
  const bodyClose = html.lastIndexOf('</body>')
  if (bodyClose !== -1) {
    return html.slice(0, bodyClose) + veScript + html.slice(bodyClose)
  }
  return html + veScript
}

export const AssemblyCanvas: React.FC<AssemblyCanvasProps> = ({
  sessionId,
  availableSources,
  frozenSnapshots,
  focusedInstanceId,
  pickedRefs,
  pingSignal,
  viewport,
  busy,
  onSelectFocusedInstance,
  onToggleSourcePage,
  onRefreshSnapshots,
  onPickElement,
}) => {
  const [pickActive, setPickActive] = useState(true)
  const [loadingHtml, setLoadingHtml] = useState(false)
  const [rawHtml, setRawHtml] = useState('')
  const [htmlError, setHtmlError] = useState<string | null>(null)
  const [fitScale, setFitScale] = useState(0.5)
  const [userZoom, setUserZoom] = useState(1)

  const stageRef = useRef<HTMLDivElement | null>(null)
  const iframeRef = useRef<HTMLIFrameElement | null>(null)
  const htmlCacheRef = useRef<Map<string, string>>(new Map())
  const channelCounterRef = useRef(0)

  const selectedPageIds = useMemo(
    () => new Set(frozenSnapshots.map((sp) => sp.page_id)),
    [frozenSnapshots],
  )

  const hasUpstreamDrift = useMemo(
    () => frozenSnapshots.some((sp) => sp.upstream_changed),
    [frozenSnapshots],
  )

  const focusedSnapshot = useMemo(
    () =>
      frozenSnapshots.find((sp) => sp.source_instance_id === focusedInstanceId) ||
      frozenSnapshots[0] ||
      null,
    [frozenSnapshots, focusedInstanceId],
  )

  const pickedCountByInstance = useMemo(() => {
    const counts = new Map<string, number>()
    for (const ref of pickedRefs) {
      counts.set(ref.source_instance_id, (counts.get(ref.source_instance_id) || 0) + 1)
    }
    return counts
  }, [pickedRefs])

  // Rotate channel per focused snapshot digest so stale postMessage events are strictly rejected
  const frameChannel = useMemo(() => {
    channelCounterRef.current += 1
    return `pf_asm_${focusedSnapshot?.source_instance_id || 'none'}_${focusedSnapshot?.content_digest?.slice(0, 8) || '0'}_${channelCounterRef.current}`
  }, [focusedSnapshot?.source_instance_id, focusedSnapshot?.content_digest])

  const instrumentedHtml = useMemo(
    () => (rawHtml ? injectReadonlyPickBridge(rawHtml, frameChannel) : ''),
    [rawHtml, frameChannel],
  )

  // Fetch frozen snapshot preview directly (same inject_pf_ids as host runtime; immune to upstream soft-delete)
  useEffect(() => {
    if (!sessionId || !focusedSnapshot) {
      setRawHtml('')
      setHtmlError(null)
      return
    }
    const cacheKey = `${sessionId}:${focusedSnapshot.source_instance_id}:${focusedSnapshot.content_digest}`
    const cached = htmlCacheRef.current.get(cacheKey)
    if (cached !== undefined) {
      setRawHtml(cached)
      setHtmlError(null)
      return
    }
    let cancelled = false
    setLoadingHtml(true)
    setHtmlError(null)
    api
      .getAssemblyFrozenPreviewHtml(sessionId, focusedSnapshot.source_instance_id)
      .then((html) => {
        if (cancelled) return
        htmlCacheRef.current.set(cacheKey, html)
        setRawHtml(html)
      })
      .catch((err) => {
        if (cancelled) return
        setRawHtml('')
        setHtmlError(err instanceof Error ? err.message : '加载冻结源页预览失败')
      })
      .finally(() => {
        if (!cancelled) setLoadingHtml(false)
      })
    return () => {
      cancelled = true
    }
  }, [sessionId, focusedSnapshot])

  // Responsive fit-to-stage calculation
  useEffect(() => {
    const el = stageRef.current
    if (!el) return
    const updateScale = () => {
      const rect = el.getBoundingClientRect()
      const availW = Math.max(240, rect.width - 48)
      const availH = Math.max(180, rect.height - 48)
      const s = Math.min(availW / viewport.width, availH / viewport.height, 1)
      setFitScale(Number.isFinite(s) && s > 0 ? s : 0.5)
    }
    updateScale()
    const ro = new ResizeObserver(updateScale)
    ro.observe(el)
    return () => ro.disconnect()
  }, [viewport.width, viewport.height])

  // Strict postMessage handler validating BOTH event.source and rotated channel
  useEffect(() => {
    const onMessage = (e: MessageEvent) => {
      const expectedWin = iframeRef.current?.contentWindow
      if (!expectedWin || e.source !== expectedWin) return
      const data = e.data
      if (!data || data.channel !== frameChannel) return
      if (!focusedSnapshot) return

      if (data.type === 've_ready') {
        expectedWin.postMessage({ channel: frameChannel, type: 've_set_present_mode', enabled: false }, '*')
        expectedWin.postMessage({ channel: frameChannel, type: 've_set_mode', enabled: false }, '*')
        expectedWin.postMessage({ channel: frameChannel, type: 've_set_pick_mode', enabled: pickActive }, '*')
        return
      }

      if (data.type === 've_pick_element' && data.pf_id) {
        const displayLabel = String(
          data.label || data.text || data.component_name || data.tag || data.pf_id,
        )
          .trim()
          .slice(0, 60)
        onPickElement({
          source_instance_id: focusedSnapshot.source_instance_id,
          page_id: focusedSnapshot.page_id,
          page_name: focusedSnapshot.name,
          version_num: focusedSnapshot.version_num,
          pf_id: String(data.pf_id),
          component_name: displayLabel,
          text_hint: data.text ? String(data.text).slice(0, 60) : undefined,
          role: data.role ? String(data.role) : undefined,
        })
      } else if (data.type === 've_pick_escape') {
        setPickActive(false)
      }
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [frameChannel, focusedSnapshot, pickActive, onPickElement])

  // Sync pick mode toggle into active iframe
  useEffect(() => {
    const win = iframeRef.current?.contentWindow
    if (win) {
      win.postMessage({ channel: frameChannel, type: 've_set_pick_mode', enabled: pickActive }, '*')
    }
  }, [pickActive, frameChannel])

  // Respond to pingSignal from right-hand chip click
  useEffect(() => {
    if (!pingSignal || !focusedSnapshot) return
    if (pingSignal.sourceInstanceId !== focusedSnapshot.source_instance_id) return
    const timer = window.setTimeout(() => {
      iframeRef.current?.contentWindow?.postMessage(
        { channel: frameChannel, type: 've_ping_control', pf_id: pingSignal.pfId },
        '*',
      )
    }, 120)
    return () => window.clearTimeout(timer)
  }, [pingSignal, focusedSnapshot, frameChannel])

  const effectiveScale = fitScale * userZoom

  return (
    <div className="h-full flex flex-col min-w-0" style={{ backgroundColor: 'var(--pf-bg-canvas)' }}>
      {/* Top Source Selector Strip */}
      <div
        className="px-3 py-2 border-b shrink-0 space-y-2"
        style={{ borderColor: 'var(--pf-divider)', backgroundColor: 'var(--pf-bg-panel)' }}
      >
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 min-w-0">
            <span className="text-[11px] font-semibold" style={{ color: 'var(--pf-text)' }}>
              源页装配池
            </span>
            <span className="text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>
              已选 {frozenSnapshots.length} / {availableSources.length}（最多 8 页，源页原样隔离运行）
            </span>
          </div>

          {hasUpstreamDrift && (
            <button
              type="button"
              disabled={busy}
              onClick={() => void onRefreshSnapshots()}
              title="部分源页已有新版本或已删除，当前默认按冻结快照稳定执行；点击可刷新到最新存活版本"
              className="px-2 py-0.5 rounded-md border text-[10px] font-medium inline-flex items-center gap-1 cursor-pointer disabled:opacity-40"
              style={{
                borderColor: 'color-mix(in srgb, #f59e0b 45%, transparent)',
                backgroundColor: 'color-mix(in srgb, #f59e0b 12%, transparent)',
                color: 'var(--pf-warn-text, #d97706)',
              }}
            >
              <AlertTriangle className="w-3 h-3" />
              <span>上游有更新 · 刷新快照</span>
              <RefreshCw className="w-2.5 h-2.5" />
            </button>
          )}
        </div>

        {availableSources.length === 0 ? (
          <div className="text-[11px] py-1" style={{ color: 'var(--pf-text-muted)' }}>
            当前项目还没有已孵化的页面（V1+）。请先在左侧普通页面中生成至少 1 个版本，再回到装配工作台组合。
          </div>
        ) : (
          <div className="flex items-center gap-1.5 overflow-x-auto pb-0.5">
            {availableSources.map((pg) => {
              const checked = selectedPageIds.has(pg.page_id)
              const isAssembled = pg.origin_kind === 'assembly'
              return (
                <button
                  key={pg.page_id}
                  type="button"
                  disabled={busy}
                  onClick={() => void onToggleSourcePage(pg.page_id)}
                  className={`px-2 py-1 rounded-lg border text-[11px] inline-flex items-center gap-1.5 shrink-0 transition cursor-pointer disabled:opacity-50 ${
                    checked ? 'ring-1 ring-[var(--pf-accent)]' : 'hover:opacity-90'
                  }`}
                  style={{
                    borderColor: checked ? 'var(--pf-accent)' : 'var(--pf-border)',
                    backgroundColor: checked ? 'var(--pf-bg-elevated)' : 'var(--pf-bg-subtle)',
                    color: 'var(--pf-text)',
                  }}
                >
                  <span
                    className={`w-3.5 h-3.5 rounded flex items-center justify-center border shrink-0 ${
                      checked
                        ? 'bg-[var(--pf-accent)] border-[var(--pf-accent)] text-white'
                        : 'border-[var(--pf-border-strong)] text-transparent'
                    }`}
                  >
                    <Check className="w-2.5 h-2.5" />
                  </span>
                  {isAssembled ? (
                    <Link2 className="w-3 h-3 shrink-0" style={{ color: 'var(--pf-accent)' }} />
                  ) : (
                    <FileCode2 className="w-3 h-3 shrink-0" style={{ color: 'var(--pf-text-muted)' }} />
                  )}
                  <span className="max-w-32 truncate font-medium">{pg.name}</span>
                  <span className="text-[10px] font-mono opacity-75">V{pg.version_num}</span>
                </button>
              )
            })}
          </div>
        )}
      </div>

      {/* Focused Artboard Switcher + Pick Controls */}
      {frozenSnapshots.length > 0 && (
        <div
          className="px-3 py-1.5 border-b flex items-center justify-between gap-2 shrink-0"
          style={{ borderColor: 'var(--pf-divider)', backgroundColor: 'var(--pf-bg-subtle)' }}
        >
          <div className="flex items-center gap-1 overflow-x-auto min-w-0">
            {frozenSnapshots.map((sp) => {
              const active = sp.source_instance_id === focusedSnapshot?.source_instance_id
              const pickCount = pickedCountByInstance.get(sp.source_instance_id) || 0
              return (
                <button
                  key={sp.source_instance_id}
                  type="button"
                  onClick={() => onSelectFocusedInstance(sp.source_instance_id)}
                  className={`px-2.5 py-1 rounded-md text-[11px] inline-flex items-center gap-1.5 shrink-0 cursor-pointer transition ${
                    active ? 'pf-btn-accent-soft font-medium' : 'pf-btn-ghost'
                  }`}
                >
                  <span className="truncate max-w-36">{sp.name}</span>
                  <span className="text-[10px] font-mono opacity-75">V{sp.version_num}</span>
                  {pickCount > 0 && (
                    <span
                      className="px-1.5 py-0.2 rounded-full text-[9px] font-semibold"
                      style={{ backgroundColor: 'var(--pf-accent)', color: '#fff' }}
                    >
                      {pickCount}
                    </span>
                  )}
                </button>
              )
            })}
          </div>

          <div className="flex items-center gap-1.5 shrink-0">
            <button
              type="button"
              onClick={() => setPickActive((v) => !v)}
              title="开启后点击画面任意控件即可注入右侧对话框"
              className={`px-2 py-1 rounded-md text-[11px] inline-flex items-center gap-1 cursor-pointer transition ${
                pickActive ? 'pf-btn-accent-soft font-medium' : 'pf-btn-ghost'
              }`}
            >
              <Crosshair className="w-3.5 h-3.5" />
              <span>{pickActive ? '拾取控件中' : '开启拾取'}</span>
            </button>
            <button
              type="button"
              onClick={() => setUserZoom(1)}
              title="适应画布"
              className="pf-btn-ghost px-2 py-1 rounded-md text-[11px] inline-flex items-center gap-1 cursor-pointer"
            >
              <Maximize2 className="w-3 h-3" />
              <span className="font-mono text-[10px]">{Math.round(effectiveScale * 100)}%</span>
            </button>
          </div>
        </div>
      )}

      {/* Main Dot-Grid Focused Artboard Stage */}
      <div
        ref={stageRef}
        className="flex-1 min-h-0 relative overflow-auto flex items-center justify-center p-6"
        style={{
          backgroundImage: 'radial-gradient(color-mix(in srgb, var(--pf-text-muted) 22%, transparent) 1px, transparent 1px)',
          backgroundSize: '18px 18px',
        }}
      >
        {!focusedSnapshot ? (
          <div className="max-w-md text-center space-y-2 p-6 rounded-2xl border" style={{ borderColor: 'var(--pf-border)', backgroundColor: 'var(--pf-bg-panel)' }}>
            <div className="text-sm font-semibold" style={{ color: 'var(--pf-text)' }}>
              装配工作台 · 无损跨页聚焦画布
            </div>
            <p className="text-xs leading-relaxed" style={{ color: 'var(--pf-text-muted)' }}>
              在上方勾选 1 个或多个已孵化页面，即可基于冻结快照聚焦查看并跨页点选具体控件；确认后由后端确定性合成无损多框宿主壳，100% 保留源页视觉样式与动态交互。
            </p>
          </div>
        ) : loadingHtml ? (
          <div className="inline-flex items-center gap-2 text-xs" style={{ color: 'var(--pf-text-muted)' }}>
            <Loader2 className="w-4 h-4 animate-spin" />
            <span>正在加载冻结快照「{focusedSnapshot.name}」V{focusedSnapshot.version_num}...</span>
          </div>
        ) : htmlError ? (
          <div className="text-xs px-4 py-3 rounded-xl border" style={{ borderColor: 'var(--pf-danger-text)', color: 'var(--pf-danger-text)', backgroundColor: 'var(--pf-bg-panel)' }}>
            {htmlError}
          </div>
        ) : (
          <div
            className="relative shadow-2xl rounded-lg overflow-hidden border shrink-0"
            style={{
              width: `${Math.round(viewport.width * effectiveScale)}px`,
              height: `${Math.round(viewport.height * effectiveScale)}px`,
              borderColor: 'var(--pf-border-strong)',
              backgroundColor: '#fff',
            }}
          >
            <iframe
              ref={iframeRef}
              key={frameChannel}
              title={`装配源页预览 - ${focusedSnapshot.name}`}
              sandbox="allow-scripts allow-forms"
              srcDoc={instrumentedHtml}
              onLoad={() => {
                const win = iframeRef.current?.contentWindow
                if (win) {
                  win.postMessage({ channel: frameChannel, type: 've_set_present_mode', enabled: false }, '*')
                  win.postMessage({ channel: frameChannel, type: 've_set_mode', enabled: false }, '*')
                  win.postMessage({ channel: frameChannel, type: 've_set_pick_mode', enabled: pickActive }, '*')
                }
              }}
              style={{
                width: `${viewport.width}px`,
                height: `${viewport.height}px`,
                transform: `scale(${effectiveScale})`,
                transformOrigin: 'top left',
                border: 0,
              }}
            />
          </div>
        )}
      </div>
    </div>
  )
}
