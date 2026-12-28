import React, { useEffect, useRef, useState } from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  FileImage,
  Layers,
  Link2,
  Loader2,
  Sparkles,
  Upload,
  X,
} from 'lucide-react'
import { api } from '../api'
import type { MasterGoBundleOut, MasterGoLayerItem } from '../types'

interface Props {
  open: boolean
  projectId: string | null
  pageId: string | null
  masterGoTokenConfigured: boolean
  initialBundle?: MasterGoBundleOut | null
  onClose: () => void
  onOpenSettings: () => void
  onApplyBundleToChat: (bundle: MasterGoBundleOut) => void
  onToast: (msg: string, type?: 'info' | 'success' | 'error') => void
}

const STATE_LABELS: Record<string, string> = {
  QUEUED: '排队中，准备连接 MasterGo 设计服务...',
  FETCHING: '正在拉取 MasterGo 全量设计分区...',
  LOCALIZING: '正在安全净化 SVG 并本地化位图资产...',
  READY: '离线设计快照编译完成',
  FAILED: '快照编译失败',
  CANCELLED: '导入已取消',
  EXPIRED: '快照已过期，请重新导入',
}

const REFERENCE_SOURCE_LABELS: Record<string, string> = {
  mcp_render: '云端自动渲染',
  user_upload: '手动上传',
  none: '无（纯结构化数据）',
}

function formatElapsedMmSs(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds))
  const mm = String(Math.floor(s / 60)).padStart(2, '0')
  const ss = String(s % 60).padStart(2, '0')
  return `${mm}:${ss}`
}

export const MasterGoImportModal: React.FC<Props> = ({
  open,
  projectId,
  pageId,
  masterGoTokenConfigured,
  initialBundle,
  onClose,
  onOpenSettings,
  onApplyBundleToChat,
  onToast,
}) => {
  const [url, setUrl] = useState('')
  const [parsing, setParsing] = useState(false)
  const [layers, setLayers] = useState<MasterGoLayerItem[]>([])
  const [selectedLayerId, setSelectedLayerId] = useState<string>('')
  const [refHash, setRefHash] = useState<string | null>(null)
  const [refPreviewUrl, setRefPreviewUrl] = useState<string | null>(null)
  const [uploadingRef, setUploadingRef] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [cancelling, setCancelling] = useState(false)
  const [bundle, setBundle] = useState<MasterGoBundleOut | null>(null)
  const [error, setError] = useState('')
  const [pollPaused, setPollPaused] = useState(false)
  const [elapsedSec, setElapsedSec] = useState(0)

  const pollTimerRef = useRef<number | null>(null)
  const elapsedTimerRef = useRef<number | null>(null)
  const pollFailCountRef = useRef(0)
  const refInputRef = useRef<HTMLInputElement | null>(null)

  const stopPolling = () => {
    if (pollTimerRef.current !== null) {
      window.clearInterval(pollTimerRef.current)
      pollTimerRef.current = null
    }
  }

  const stopElapsedTimer = () => {
    if (elapsedTimerRef.current !== null) {
      window.clearInterval(elapsedTimerRef.current)
      elapsedTimerRef.current = null
    }
  }

  useEffect(() => {
    if (open) {
      setError('')
      setLayers([])
      setSelectedLayerId('')
      setRefHash(null)
      setRefPreviewUrl(null)
      setPollPaused(false)
      pollFailCountRef.current = 0
      if (
        initialBundle &&
        ['READY', 'QUEUED', 'FETCHING', 'LOCALIZING'].includes(initialBundle.state)
      ) {
        setBundle(initialBundle)
        const startMs = Date.parse(initialBundle.created_at)
        setElapsedSec(Number.isFinite(startMs) ? Math.max(0, Math.floor((Date.now() - startMs) / 1000)) : 0)
      } else {
        setBundle(null)
        setElapsedSec(0)
      }
    } else {
      stopPolling()
      stopElapsedTimer()
    }
    return () => {
      stopPolling()
      stopElapsedTimer()
    }
  }, [open, initialBundle])

  const bundleId = bundle?.id
  const bundleState = bundle?.state
  const bundleCreatedAt = bundle?.created_at

  useEffect(() => {
    stopPolling()
    stopElapsedTimer()
    if (!open || !projectId || !bundleId || !bundleState) return
    if (!['QUEUED', 'FETCHING', 'LOCALIZING'].includes(bundleState)) return

    const createdMs = bundleCreatedAt ? Date.parse(bundleCreatedAt) : NaN
    if (Number.isFinite(createdMs)) {
      setElapsedSec(Math.max(0, Math.floor((Date.now() - createdMs) / 1000)))
    }
    elapsedTimerRef.current = window.setInterval(() => {
      setElapsedSec((prev) => prev + 1)
    }, 1000)

    if (pollPaused) {
      return () => {
        stopElapsedTimer()
      }
    }

    pollTimerRef.current = window.setInterval(async () => {
      try {
        const latest = await api.getMasterGoBundle(projectId, bundleId)
        pollFailCountRef.current = 0
        setBundle(latest)
        if (!['QUEUED', 'FETCHING', 'LOCALIZING'].includes(latest.state)) {
          stopPolling()
          stopElapsedTimer()
        }
      } catch (err) {
        pollFailCountRef.current += 1
        if (pollFailCountRef.current >= 3) {
          stopPolling()
          setPollPaused(true)
          setError(
            err instanceof Error
              ? `连续 3 次查询进度失败：${err.message}`
              : '连续 3 次查询进度失败，请检查网络后点击「继续检查进度」。',
          )
        }
      }
    }, 1500)
    return () => {
      stopPolling()
      stopElapsedTimer()
    }
  }, [open, projectId, bundleId, bundleState, bundleCreatedAt, pollPaused])

  if (!open) return null

  const isCompiling = bundle !== null && ['QUEUED', 'FETCHING', 'LOCALIZING'].includes(bundle.state)
  const isReady = bundle !== null && bundle.state === 'READY'

  const handleParseUrl = async () => {
    if (!projectId) return
    const trimmed = url.trim()
    if (!trimmed) {
      setError('请粘贴 MasterGo 设计稿链接（https://mastergo.com/file/... 或 mastergo_mcp://...）')
      return
    }
    setParsing(true)
    setError('')
    setLayers([])
    setSelectedLayerId('')
    try {
      const res = await api.listMasterGoPages(projectId, trimmed)
      setLayers(res.layers)
      if (res.resolved_layer_id) {
        setSelectedLayerId(res.resolved_layer_id)
      } else if (res.layers.length === 1) {
        setSelectedLayerId(res.layers[0].id)
      } else if (res.layers.length === 0) {
        setError('该页面下未检测到可选画板，请确认链接指向包含画板的页面。')
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : '解析 MasterGo 链接失败')
    } finally {
      setParsing(false)
    }
  }

  const handleUploadOptionalRef = async (file: File | undefined) => {
    if (!file || !projectId) return
    setUploadingRef(true)
    setError('')
    try {
      const up = await api.uploadDeconstructImage(projectId, file)
      setRefHash(up.source_hash)
      setRefPreviewUrl(up.image_url)
      onToast('已附带可选参考截图（将在编译时校验宽高比）', 'success')
    } catch (err) {
      setError(err instanceof Error ? err.message : '上传参考截图失败')
    } finally {
      setUploadingRef(false)
      if (refInputRef.current) refInputRef.current.value = ''
    }
  }

  const handleStartImport = async () => {
    if (!projectId || !pageId) return
    const trimmed = url.trim()
    if (!trimmed) {
      setError('请先粘贴 MasterGo 设计稿链接')
      return
    }
    setSubmitting(true)
    setError('')
    setPollPaused(false)
    pollFailCountRef.current = 0
    setElapsedSec(0)
    try {
      const created = await api.startMasterGoImport(projectId, {
        url: trimmed,
        page_id: pageId,
        layer_id: selectedLayerId || undefined,
        optional_reference_image_hash: refHash || undefined,
      })
      setBundle(created)
    } catch (err) {
      setError(err instanceof Error ? err.message : '启动 MasterGo 导入失败')
    } finally {
      setSubmitting(false)
    }
  }

  const handleCancelImport = async () => {
    if (!projectId || !bundle) return
    setCancelling(true)
    try {
      const updated = await api.cancelMasterGoBundle(projectId, bundle.id)
      setBundle(updated)
      stopPolling()
      onToast('已取消 MasterGo 导入并清理临时文件', 'info')
    } catch (err) {
      setError(err instanceof Error ? err.message : '取消导入失败')
    } finally {
      setCancelling(false)
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4"
      style={{ backgroundColor: 'rgba(10, 14, 24, 0.62)', backdropFilter: 'blur(4px)' }}
    >
      <div
        className="pf-card w-full max-w-xl overflow-hidden flex flex-col max-h-[88vh]"
        style={{ backgroundColor: 'var(--pf-bg-elevated)', borderColor: 'var(--pf-border-strong)' }}
      >
        {/* Header */}
        <div
          className="px-4 py-3 border-b flex items-center justify-between gap-2"
          style={{ borderColor: 'var(--pf-divider)' }}
        >
          <div className="flex items-center gap-2 min-w-0">
            <Layers className="w-4 h-4 shrink-0" style={{ color: 'var(--pf-accent)' }} />
            <span className="text-sm font-semibold truncate" style={{ color: 'var(--pf-text)' }}>
              从 MasterGo 导入设计快照（仅空白页 V1）
            </span>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1 rounded hover:opacity-80 cursor-pointer"
            style={{ color: 'var(--pf-text-muted)' }}
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Body */}
        <div className="p-4 space-y-4 overflow-y-auto text-xs">
          {!masterGoTokenConfigured && (
            <div
              className="rounded-lg border p-3 flex items-center justify-between gap-3"
              style={{
                backgroundColor: 'var(--pf-warn-bg)',
                borderColor: 'var(--pf-warn-border)',
                color: 'var(--pf-warn-text)',
              }}
            >
              <div className="flex items-center gap-2">
                <AlertTriangle className="w-4 h-4 shrink-0" />
                <span>尚未配置个人 MasterGo 访问令牌，请先在「设置」中保存 Token。</span>
              </div>
              <button
                type="button"
                onClick={() => {
                  onClose()
                  onOpenSettings()
                }}
                className="pf-btn px-2.5 py-1 text-[11px] font-medium shrink-0 cursor-pointer"
              >
                去配置
              </button>
            </div>
          )}

          {error && (
            <div
              className="rounded-lg border p-2.5 text-xs flex items-start gap-2"
              style={{
                backgroundColor: 'var(--pf-danger-bg)',
                borderColor: 'var(--pf-danger-border)',
                color: 'var(--pf-danger-text)',
              }}
            >
              <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
              <span className="leading-relaxed">{error}</span>
            </div>
          )}

          {/* Step 1: URL + Layer selection + Optional Ref PNG */}
          {!isCompiling && !isReady && (
            <div className="space-y-3.5">
              <div className="space-y-1.5">
                <label className="text-xs font-medium block" style={{ color: 'var(--pf-text-secondary)' }}>
                  1. 粘贴 MasterGo 设计稿链接
                </label>
                <div className="flex items-center gap-2">
                  <div className="relative flex-1">
                    <Link2
                      className="w-3.5 h-3.5 absolute left-2.5 top-1/2 -translate-y-1/2"
                      style={{ color: 'var(--pf-text-muted)' }}
                    />
                    <input
                      type="text"
                      value={url}
                      onChange={(e) => {
                        setUrl(e.target.value)
                        setLayers([])
                        setSelectedLayerId('')
                        setError('')
                        setBundle((prev) =>
                          prev && ['FAILED', 'CANCELLED', 'EXPIRED'].includes(prev.state) ? null : prev,
                        )
                      }}
                      placeholder="https://mastergo.com/file/... 或 mastergo_mcp://<file_id>?page_id=...&layer_id=..."
                      className="pf-input w-full pl-8 pr-3 py-2 text-xs font-mono"
                    />
                  </div>
                  <button
                    type="button"
                    onClick={handleParseUrl}
                    disabled={parsing || !url.trim() || !masterGoTokenConfigured}
                    className="pf-btn px-3 py-2 text-xs font-medium whitespace-nowrap cursor-pointer disabled:opacity-45"
                  >
                    {parsing ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : '解析画板'}
                  </button>
                </div>
                <p className="text-[11px]" style={{ color: 'var(--pf-text-muted)' }}>
                  支持 <code>https://mastergo.com/file/...</code> 与 <code>mastergo_mcp://...</code> 协议链接（含 <code>layer_id</code> / <code>source_layer_id</code> 或 <code>page_id</code>，不支持 <code>/goto/</code> 短链）。
                </p>
              </div>

              {layers.length > 0 && (
                <div className="space-y-1.5">
                  <label className="text-xs font-medium block" style={{ color: 'var(--pf-text-secondary)' }}>
                    2. 选择目标画板（单选）
                  </label>
                  <div className="max-h-40 overflow-y-auto space-y-1 pr-1">
                    {layers.map((layer) => {
                      const active = selectedLayerId === layer.id
                      return (
                        <button
                          key={layer.id}
                          type="button"
                          onClick={() => setSelectedLayerId(layer.id)}
                          className="w-full text-left px-3 py-2 rounded-lg border flex items-center justify-between gap-2 cursor-pointer transition"
                          style={{
                            borderColor: active ? 'var(--pf-accent)' : 'var(--pf-border)',
                            backgroundColor: active ? 'var(--pf-accent-soft)' : 'var(--pf-bg-subtle)',
                            color: 'var(--pf-text)',
                          }}
                        >
                          <span className="font-medium truncate">{layer.name}</span>
                          <span className="text-[10px] font-mono shrink-0" style={{ color: 'var(--pf-text-muted)' }}>
                            {layer.width > 0 && layer.height > 0 ? `${layer.width}×${layer.height} · ` : ''}
                            {layer.id}
                          </span>
                        </button>
                      )
                    })}
                  </div>
                </div>
              )}

              {/* Optional Reference PNG */}
              <div
                className="rounded-lg border p-3 space-y-2"
                style={{ borderColor: 'var(--pf-border)', backgroundColor: 'var(--pf-bg-subtle)' }}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium flex items-center gap-1.5" style={{ color: 'var(--pf-text-secondary)' }}>
                    <FileImage className="w-3.5 h-3.5" style={{ color: 'var(--pf-accent)' }} />
                    可选：附带设计稿参考截图（PNG）
                  </span>
                  <input
                    ref={refInputRef}
                    type="file"
                    accept="image/png,image/jpeg,image/webp"
                    className="hidden"
                    onChange={(e) => handleUploadOptionalRef(e.target.files?.[0])}
                  />
                  <div className="flex items-center gap-2">
                    {refHash && (
                      <button
                        type="button"
                        onClick={() => {
                          setRefHash(null)
                          setRefPreviewUrl(null)
                        }}
                        className="text-[11px] underline cursor-pointer"
                        style={{ color: 'var(--pf-text-muted)' }}
                      >
                        移除
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={uploadingRef}
                      onClick={() => refInputRef.current?.click()}
                      className="pf-btn px-2.5 py-1 text-[11px] flex items-center gap-1 cursor-pointer disabled:opacity-45"
                    >
                      {uploadingRef ? <Loader2 className="w-3 h-3 animate-spin" /> : <Upload className="w-3 h-3" />}
                      {refHash ? '重选截图' : '上传参考图'}
                    </button>
                  </div>
                </div>
                <p className="text-[11px]" style={{ color: 'var(--pf-text-muted)' }}>
                  留空时系统自动尝试云端渲染（若云端渲染不可用将自动降级，不影响编译）；若手动上传，须与画板宽高比一致（偏差 ≤5%）。
                </p>
                {refPreviewUrl && (
                  <img
                    src={refPreviewUrl}
                    alt="参考截图预览"
                    className="max-h-24 rounded border object-contain"
                    style={{ borderColor: 'var(--pf-border)' }}
                  />
                )}
              </div>

              {bundle && (bundle.state === 'FAILED' || bundle.state === 'CANCELLED' || bundle.state === 'EXPIRED') && (
                <div
                  className="rounded-lg border p-2.5 text-xs flex flex-wrap items-center justify-between gap-2"
                  style={{
                    backgroundColor: bundle.state === 'EXPIRED' ? 'var(--pf-warn-bg)' : 'var(--pf-danger-bg)',
                    borderColor: bundle.state === 'EXPIRED' ? 'var(--pf-warn-border)' : 'var(--pf-danger-border)',
                    color: bundle.state === 'EXPIRED' ? 'var(--pf-warn-text)' : 'var(--pf-danger-text)',
                  }}
                >
                  <span className="leading-relaxed">
                    上次导入状态：{STATE_LABELS[bundle.state] || bundle.state}
                    {bundle.error_message ? ` — ${bundle.error_message}` : ''}
                  </span>
                  {bundle.state === 'FAILED' && bundle.error_code === 'MASTERGO_AUTH_ERROR' && (
                    <button
                      type="button"
                      onClick={() => {
                        onClose()
                        onOpenSettings()
                      }}
                      className="pf-btn px-2.5 py-1 text-[11px] font-medium shrink-0 cursor-pointer"
                    >
                      去更新 Token
                    </button>
                  )}
                </div>
              )}
            </div>
          )}

          {/* Step 2: Compiling progress */}
          {isCompiling && bundle && (
            <div className="py-6 flex flex-col items-center justify-center gap-3 text-center">
              <Loader2 className="w-8 h-8 animate-spin" style={{ color: 'var(--pf-accent)' }} />
              <div className="text-sm font-medium" style={{ color: 'var(--pf-text)' }}>
                {STATE_LABELS[bundle.state] || bundle.state}
              </div>
              <div className="text-xs font-mono" style={{ color: 'var(--pf-text-secondary)' }}>
                已用时 {formatElapsedMmSs(elapsedSec)}
              </div>
              {elapsedSec >= 15 && (
                <p className="text-[11px] max-w-md" style={{ color: 'var(--pf-warn-text)' }}>
                  复杂画板包含较多分区或高清图片，或当前正在排队等待，请耐心等待片刻，无需重复点击。
                </p>
              )}
              <p className="text-xs max-w-md" style={{ color: 'var(--pf-text-muted)' }}>
                正在后台离线编译画板 <code>{bundle.layer_id}</code>，下载位图并净化矢量 SVG。完成后即可脱离 MasterGo 离线生成 V1。
              </p>
              <div className="flex items-center gap-2">
                {pollPaused && (
                  <button
                    type="button"
                    onClick={() => {
                      pollFailCountRef.current = 0
                      setError('')
                      setPollPaused(false)
                    }}
                    className="pf-btn px-3 py-1.5 rounded-md text-xs font-medium cursor-pointer"
                  >
                    继续检查进度
                  </button>
                )}
                <button
                  type="button"
                  onClick={handleCancelImport}
                  disabled={cancelling}
                  className="pf-pill-danger px-3 py-1.5 rounded-md text-xs font-medium cursor-pointer disabled:opacity-45"
                >
                  {cancelling ? '正在取消...' : '取消导入'}
                </button>
              </div>
            </div>
          )}

          {/* Step 3: Summary Confirmation */}
          {isReady && bundle && (
            <div className="space-y-3">
              <div
                className="rounded-lg border p-3.5 space-y-2"
                style={{
                  backgroundColor: 'var(--pf-bg-subtle)',
                  borderColor: 'var(--pf-border-strong)',
                }}
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5 font-semibold text-sm" style={{ color: 'var(--pf-text)' }}>
                    <CheckCircle2 className="w-4 h-4 shrink-0" style={{ color: '#10b981' }} />
                    <span className="truncate">{bundle.frame_name || `画板 ${bundle.layer_id}`}</span>
                  </div>
                  <span className="text-[11px] font-mono px-2 py-0.5 rounded" style={{ backgroundColor: 'var(--pf-accent-soft)', color: 'var(--pf-accent)' }}>
                    {bundle.canvas_width}×{bundle.canvas_height}
                  </span>
                </div>

                <div className="grid grid-cols-3 gap-2 pt-1">
                  <div className="rounded p-2 text-center" style={{ backgroundColor: 'var(--pf-bg-elevated)' }}>
                    <div className="text-base font-semibold font-mono" style={{ color: 'var(--pf-text)' }}>
                      {bundle.section_count}
                    </div>
                    <div className="text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>设计分区</div>
                  </div>
                  <div className="rounded p-2 text-center" style={{ backgroundColor: 'var(--pf-bg-elevated)' }}>
                    <div className="text-base font-semibold font-mono" style={{ color: 'var(--pf-text)' }}>
                      {bundle.png_count}
                    </div>
                    <div className="text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>本地化 PNG</div>
                  </div>
                  <div className="rounded p-2 text-center" style={{ backgroundColor: 'var(--pf-bg-elevated)' }}>
                    <div className="text-base font-semibold font-mono" style={{ color: 'var(--pf-text)' }}>
                      {bundle.svg_count}
                    </div>
                    <div className="text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>净化 SVG</div>
                  </div>
                </div>
                <div
                  className="rounded px-2.5 py-1.5 flex items-center justify-between text-[11px]"
                  style={{ backgroundColor: 'var(--pf-bg-elevated)' }}
                >
                  <span style={{ color: 'var(--pf-text-muted)' }}>参考图状态</span>
                  <span className="font-medium" style={{ color: 'var(--pf-text)' }}>
                    {REFERENCE_SOURCE_LABELS[bundle.reference_source] || '无（纯结构化数据）'}
                  </span>
                </div>
              </div>

              {bundle.degraded_warnings.length > 0 && (
                <div
                  className="rounded-lg border p-2.5 space-y-1 text-[11px]"
                  style={{
                    backgroundColor: 'var(--pf-warn-bg)',
                    borderColor: 'var(--pf-warn-border)',
                    color: 'var(--pf-warn-text)',
                  }}
                >
                  {bundle.degraded_warnings.map((w, idx) => (
                    <div key={idx} className="flex items-start gap-1.5">
                      <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-0.5" />
                      <span>{w}</span>
                    </div>
                  ))}
                </div>
              )}

              <div className="flex items-center justify-between text-[11px]" style={{ color: 'var(--pf-text-muted)' }}>
                <span>快照 ID: <code>{bundle.id}</code></span>
                <button
                  type="button"
                  onClick={() => setBundle(null)}
                  className="underline cursor-pointer"
                >
                  重新导入其他画板
                </button>
              </div>
            </div>
          )}
        </div>

        {/* Footer */}
        <div
          className="px-4 py-3 border-t flex items-center justify-end gap-2"
          style={{ borderColor: 'var(--pf-divider)' }}
        >
          <button type="button" onClick={onClose} className="pf-btn px-3 py-1.5 text-xs cursor-pointer">
            关闭
          </button>
          {!isCompiling && !isReady && (
            <button
              type="button"
              onClick={handleStartImport}
              disabled={submitting || !masterGoTokenConfigured || !url.trim() || (!selectedLayerId && layers.length > 0)}
              className="pf-btn-primary px-3.5 py-1.5 text-xs font-medium flex items-center gap-1.5 cursor-pointer disabled:opacity-45"
            >
              {submitting ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Layers className="w-3.5 h-3.5" />}
              开始编译离线快照
            </button>
          )}
          {isReady && bundle && (
            <button
              type="button"
              onClick={() => {
                onApplyBundleToChat(bundle)
                onClose()
              }}
              className="pf-btn-primary px-3.5 py-1.5 text-xs font-medium flex items-center gap-1.5 cursor-pointer"
            >
              <Sparkles className="w-3.5 h-3.5" />
              填入对话生成 V1
            </button>
          )}
        </div>
      </div>
    </div>
  )
}
