import React, { useEffect, useMemo, useRef, useState } from 'react'
import {
  Blocks,
  Check,
  CheckSquare,
  Info,
  Link2,
  Loader2,
  MousePointerClick,
  Plus,
  Redo2,
  Search,
  Sparkles,
  Square,
  Trash2,
  Undo2,
  Upload,
  X,
  ZoomIn,
  ZoomOut,
} from 'lucide-react'
import { api } from '../api'
import type {
  CroppedAssetOut,
  CropRect,
  DeconstructImageOut,
  DeconstructItem,
  SharedElement,
} from '../types'

interface EditableDeconstructNode extends DeconstructItem {
  checked: boolean
  origin: 'ai' | 'manual'
  linkedElementId: string | null
}

interface DesignDeconstructModalProps {
  open: boolean
  projectId: string | null
  sharedElements: SharedElement[]
  onClose: () => void
  onBringToChat: (payload: {
    privateAssets: CroppedAssetOut[]
    sharedElements: SharedElement[]
    referenceImageHash: string
    referenceImageUrl: string
  }) => void
  onSharedElementsUpdated: () => Promise<void> | void
  onOpenByokModal: () => void
  onToast: (msg: string, tone?: 'info' | 'success' | 'error') => void
}

const CATEGORIES = ['检索控件', '状态筛选', '数据展示', '详情交互', '表单输入', '操作反馈', '导航布局', '设计稿拆解', '通用控件']

type DragState =
  | {
      kind: 'move'
      id: string
      startX: number
      startY: number
      origRect: CropRect
    }
  | {
      kind: 'resize'
      id: string
      handle: 'nw' | 'n' | 'ne' | 'e' | 'se' | 's' | 'sw' | 'w'
      startX: number
      startY: number
      origRect: CropRect
    }
  | {
      kind: 'draw'
      startX: number
      startY: number
      currX: number
      currY: number
    }

function clampRect(rect: CropRect, maxW: number, maxH: number): CropRect {
  const x = Math.max(0, Math.min(Math.max(0, maxW - 4), Math.round(rect.x)))
  const y = Math.max(0, Math.min(Math.max(0, maxH - 4), Math.round(rect.y)))
  const w = Math.max(4, Math.min(maxW - x, Math.round(rect.w)))
  const h = Math.max(4, Math.min(maxH - y, Math.round(rect.h)))
  return { x, y, w, h }
}

function makeManualNode(rect: CropRect, index: number): EditableDeconstructNode {
  return {
    temp_id: `manual_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`,
    name: `手工图元 ${index}`,
    category: '设计稿拆解',
    rect,
    appearance_desc: '',
    effect_desc: '',
    interaction_desc: '',
    base_width: rect.w,
    base_height: rect.h,
    checked: true,
    origin: 'manual',
    linkedElementId: null,
  }
}

export const DesignDeconstructModal: React.FC<DesignDeconstructModalProps> = ({
  open,
  projectId,
  sharedElements,
  onClose,
  onBringToChat,
  onSharedElementsUpdated,
  onOpenByokModal,
  onToast,
}) => {
  const [imageInfo, setImageInfo] = useState<DeconstructImageOut | null>(null)
  const [nodes, setNodes] = useState<EditableDeconstructNode[]>([])
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [undoStack, setUndoStack] = useState<EditableDeconstructNode[][]>([])
  const [redoStack, setRedoStack] = useState<EditableDeconstructNode[][]>([])

  const [drawMode, setDrawMode] = useState(false)
  const [zoom, setZoom] = useState(1)
  const [uploading, setUploading] = useState(false)
  const [extracting, setExtracting] = useState(false)
  const [extractElapsedSec, setExtractElapsedSec] = useState(0)
  const [extractWarnings, setExtractWarnings] = useState<string[]>([])
  const [submittingAction, setSubmittingAction] = useState<'chat' | 'promote' | null>(null)

  const [sharedQuery, setSharedQuery] = useState('')
  const [dragState, setDragState] = useState<DragState | null>(null)
  const [draftDrawRect, setDraftDrawRect] = useState<CropRect | null>(null)

  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const svgRef = useRef<SVGSVGElement | null>(null)
  const extractAbortRef = useRef<AbortController | null>(null)
  const snapshotBeforeDragRef = useRef<EditableDeconstructNode[] | null>(null)

  useEffect(() => {
    if (!extracting) return
    const started = Date.now()
    setExtractElapsedSec(0)
    const timer = window.setInterval(() => {
      setExtractElapsedSec(Math.floor((Date.now() - started) / 1000))
    }, 500)
    return () => window.clearInterval(timer)
  }, [extracting])

  useEffect(() => {
    if (!open) {
      extractAbortRef.current?.abort()
      extractAbortRef.current = null
      setExtracting(false)
      setDragState(null)
      setDraftDrawRect(null)
    }
  }, [open])

  const selectedNode = useMemo(
    () => nodes.find((n) => n.temp_id === selectedId) || null,
    [nodes, selectedId],
  )

  const filteredShared = useMemo(() => {
    const q = sharedQuery.trim().toLowerCase()
    if (!q) return sharedElements.slice(0, 12)
    return sharedElements
      .filter(
        (e) =>
          e.name.toLowerCase().includes(q) ||
          e.category.toLowerCase().includes(q) ||
          (e.description || '').toLowerCase().includes(q),
      )
      .slice(0, 12)
  }, [sharedElements, sharedQuery])

  const commitNodes = (next: EditableDeconstructNode[], recordHistory = true) => {
    if (recordHistory) {
      setUndoStack((prev) => [...prev.slice(-29), nodes])
      setRedoStack([])
    }
    setNodes(next)
  }

  const handleUndo = () => {
    if (!undoStack.length) return
    const previous = undoStack[undoStack.length - 1]
    setUndoStack((prev) => prev.slice(0, -1))
    setRedoStack((prev) => [...prev, nodes])
    setNodes(previous)
    if (selectedId && !previous.some((n) => n.temp_id === selectedId)) {
      setSelectedId(previous[0]?.temp_id ?? null)
    }
  }

  const handleRedo = () => {
    if (!redoStack.length) return
    const next = redoStack[redoStack.length - 1]
    setRedoStack((prev) => prev.slice(0, -1))
    setUndoStack((prev) => [...prev, nodes])
    setNodes(next)
  }

  const toCanvasPoint = (clientX: number, clientY: number): { x: number; y: number } => {
    if (!svgRef.current || !imageInfo) return { x: 0, y: 0 }
    const rect = svgRef.current.getBoundingClientRect()
    const scaleX = imageInfo.width / Math.max(1, rect.width)
    const scaleY = imageInfo.height / Math.max(1, rect.height)
    return {
      x: Math.max(0, Math.min(imageInfo.width, (clientX - rect.left) * scaleX)),
      y: Math.max(0, Math.min(imageInfo.height, (clientY - rect.top) * scaleY)),
    }
  }

  useEffect(() => {
    if (!dragState || !imageInfo) return

    const onMove = (e: PointerEvent) => {
      const pt = toCanvasPoint(e.clientX, e.clientY)
      if (dragState.kind === 'draw') {
        const x = Math.min(dragState.startX, pt.x)
        const y = Math.min(dragState.startY, pt.y)
        const w = Math.abs(pt.x - dragState.startX)
        const h = Math.abs(pt.y - dragState.startY)
        setDraftDrawRect(clampRect({ x, y, w: Math.max(4, w), h: Math.max(4, h) }, imageInfo.width, imageInfo.height))
        return
      }

      const dx = pt.x - dragState.startX
      const dy = pt.y - dragState.startY
      const orig = dragState.origRect

      let nextRect: CropRect = { ...orig }
      if (dragState.kind === 'move') {
        const nx = Math.max(0, Math.min(imageInfo.width - orig.w, Math.round(orig.x + dx)))
        const ny = Math.max(0, Math.min(imageInfo.height - orig.h, Math.round(orig.y + dy)))
        nextRect = { x: nx, y: ny, w: orig.w, h: orig.h }
      } else if (dragState.kind === 'resize') {
        let left = orig.x
        let top = orig.y
        let right = orig.x + orig.w
        let bottom = orig.y + orig.h
        if (dragState.handle.includes('w')) left = Math.max(0, Math.min(right - 4, Math.round(orig.x + dx)))
        if (dragState.handle.includes('e')) right = Math.min(imageInfo.width, Math.max(left + 4, Math.round(orig.x + orig.w + dx)))
        if (dragState.handle.includes('n')) top = Math.max(0, Math.min(bottom - 4, Math.round(orig.y + dy)))
        if (dragState.handle.includes('s')) bottom = Math.min(imageInfo.height, Math.max(top + 4, Math.round(orig.y + orig.h + dy)))
        nextRect = { x: left, y: top, w: right - left, h: bottom - top }
      }

      setNodes((prev) =>
        prev.map((n) =>
          n.temp_id === dragState.id
            ? { ...n, rect: nextRect, base_width: nextRect.w, base_height: nextRect.h }
            : n,
        ),
      )
    }

    const onUp = () => {
      if (dragState.kind === 'draw') {
        if (draftDrawRect && draftDrawRect.w >= 6 && draftDrawRect.h >= 6) {
          const created = makeManualNode(draftDrawRect, nodes.length + 1)
          commitNodes([...nodes, created], true)
          setSelectedId(created.temp_id)
          setDrawMode(false)
        }
        setDraftDrawRect(null)
      } else if (snapshotBeforeDragRef.current) {
        const before = snapshotBeforeDragRef.current
        const beforeNode = before.find((x) => x.temp_id === dragState.id)
        const afterNode = nodes.find((x) => x.temp_id === dragState.id)
        if (
          beforeNode &&
          afterNode &&
          JSON.stringify(beforeNode.rect) !== JSON.stringify(afterNode.rect)
        ) {
          setUndoStack((prev) => [...prev.slice(-29), before])
          setRedoStack([])
        }
      }
      snapshotBeforeDragRef.current = null
      setDragState(null)
    }

    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
    return () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
    }
  }, [dragState, draftDrawRect, imageInfo, nodes])

  if (!open) return null

  const handleUploadFile = async (file: File) => {
    if (!projectId) {
      onToast('请先选择或创建项目后再拆解设计稿', 'error')
      return
    }
    setUploading(true)
    setExtractWarnings([])
    try {
      const out = await api.uploadDeconstructImage(projectId, file)
      setImageInfo(out)
      setNodes([])
      setSelectedId(null)
      setUndoStack([])
      setRedoStack([])
      setZoom(1)
      onToast(`设计稿已安全归一化 (${out.width}×${out.height})，可点击「AI 识别图元」或直接手画框`, 'success')
    } catch (err) {
      onToast(err instanceof Error ? err.message : '设计稿上传失败', 'error')
    } finally {
      setUploading(false)
    }
  }

  const handleAiExtract = async () => {
    if (!projectId || !imageInfo || extracting) return
    const ctrl = new AbortController()
    extractAbortRef.current = ctrl
    setExtracting(true)
    setExtractWarnings([])
    try {
      const res = await api.extractDeconstructItems(projectId, imageInfo.source_hash, ctrl.signal)
      const mapped: EditableDeconstructNode[] = res.items.map((item, i) => ({
        ...item,
        checked: i < 10,
        origin: 'ai',
        linkedElementId: null,
      }))
      commitNodes(mapped, nodes.length > 0)
      setSelectedId(mapped[0]?.temp_id ?? null)
      setExtractWarnings(res.warnings || [])
      onToast(
        `识别出 ${mapped.length} 个组件 (${(res.latency_ms / 1000).toFixed(1)}s${res.repaired ? ' · 含结构修复' : ''})`,
        'success',
      )
    } catch (err) {
      if ((err as Error)?.name === 'AbortError') {
        onToast('已停止识别并丢弃本次结果（已发出的模型调用可能仍计入额度）', 'info')
      } else {
        const msg = err instanceof Error ? err.message : 'AI 识别失败'
        if (msg.includes('API_KEY_REQUIRED')) {
          onToast('请先配置您的个人 API Key 后再使用 AI 识别，或直接切换「手画框」标注', 'error')
          onOpenByokModal()
        } else {
          onToast(`${msg}（可直接点「+ 手画框」兜底）`, 'error')
        }
      }
    } finally {
      setExtracting(false)
      if (extractAbortRef.current === ctrl) {
        extractAbortRef.current = null
      }
    }
  }

  const updateSelectedNode = (patch: Partial<EditableDeconstructNode>, withHistory = false) => {
    if (!selectedNode || !imageInfo) return
    const updated = nodes.map((n) => {
      if (n.temp_id !== selectedNode.temp_id) return n
      const merged = { ...n, ...patch }
      if (patch.rect) {
        merged.rect = clampRect(patch.rect, imageInfo.width, imageInfo.height)
      }
      return merged
    })
    commitNodes(updated, withHistory)
  }

  const deleteNode = (id: string) => {
    const next = nodes.filter((n) => n.temp_id !== id)
    commitNodes(next, true)
    if (selectedId === id) {
      setSelectedId(next[0]?.temp_id ?? null)
    }
  }

  const handleBringToChat = async () => {
    if (!projectId || !imageInfo) return
    const checked = nodes.filter((n) => n.checked)
    if (checked.length === 0) {
      onToast('请至少勾选 1 个图元', 'error')
      return
    }
    if (checked.length > 12) {
      onToast('单轮对话最多带入 12 个图元，请先精简勾选数量', 'error')
      return
    }

    const linkedShared: SharedElement[] = []
    const toCrop: EditableDeconstructNode[] = []
    for (const item of checked) {
      if (item.linkedElementId) {
        const found = sharedElements.find((s) => s.id === item.linkedElementId)
        if (found) {
          linkedShared.push(found)
          continue
        }
      }
      toCrop.push(item)
    }

    setSubmittingAction('chat')
    try {
      let cropped: CroppedAssetOut[] = []
      if (toCrop.length > 0) {
        const res = await api.cropDeconstructItems(
          projectId,
          imageInfo.source_hash,
          toCrop.map(({ checked: _c, origin: _o, linkedElementId: _l, ...rest }) => rest),
        )
        cropped = res.crops
      }
      onBringToChat({
        privateAssets: cropped,
        sharedElements: linkedShared,
        referenceImageHash: imageInfo.source_hash,
        referenceImageUrl: imageInfo.image_url,
      })
      onClose()
      onToast(
        `已精准裁切并带入 ${cropped.length} 个私有图元${linkedShared.length ? ` + ${linkedShared.length} 个共享图元` : ''}至对话（零污染共享库）`,
        'success',
      )
    } catch (err) {
      onToast(err instanceof Error ? err.message : '裁切图元失败', 'error')
    } finally {
      setSubmittingAction(null)
    }
  }

  const handlePromoteSelected = async () => {
    if (!projectId || !imageInfo) return
    const toPromote = nodes.filter((n) => n.checked && !n.linkedElementId)
    if (toPromote.length === 0) {
      onToast('请勾选尚未关联共享库的新拆解图元后再存入共享图元库', 'error')
      return
    }
    if (
      !window.confirm(
        `确定将勾中的 ${toPromote.length} 个标准组件精选存入全员共享图元库吗？（建议只沉淀可跨项目复用的通用组件）`,
      )
    ) {
      return
    }
    setSubmittingAction('promote')
    try {
      const cropRes = await api.cropDeconstructItems(
        projectId,
        imageInfo.source_hash,
        toPromote.map(({ checked: _c, origin: _o, linkedElementId: _l, ...rest }) => rest),
      )
      const createdMap = new Map<string, SharedElement>()
      for (const crop of cropRes.crops) {
        const promo = await api.promoteDeconstructCrop(projectId, {
          crop_hash: crop.crop_hash,
          name: crop.name,
          category: crop.category,
          appearance_desc: crop.appearance_desc,
          effect_desc: crop.effect_desc,
          interaction_desc: crop.interaction_desc,
          base_width: crop.base_width,
          base_height: crop.base_height,
        })
        createdMap.set(crop.temp_id, promo)
      }
      await onSharedElementsUpdated()
      setNodes((prev) =>
        prev.map((n) => {
          const hit = createdMap.get(n.temp_id)
          return hit ? { ...n, linkedElementId: hit.id } : n
        }),
      )
      onToast(`已将 ${createdMap.size} 个精选图元写入团队共享库并自动关联`, 'success')
    } catch (err) {
      onToast(err instanceof Error ? err.message : '存入共享图元库失败', 'error')
    } finally {
      setSubmittingAction(null)
    }
  }

  const checkedCount = nodes.filter((n) => n.checked).length

  return (
    <div className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-3 lg:p-5">
      <div
        className="w-[95vw] max-w-[1380px] h-[90vh] rounded-2xl border flex flex-col overflow-hidden shadow-2xl"
        style={{
          backgroundColor: 'var(--pf-bg-panel)',
          borderColor: 'var(--pf-border-strong)',
          color: 'var(--pf-text)',
        }}
      >
        {/* Header */}
        <div
          className="px-5 py-3 border-b flex flex-wrap items-center justify-between gap-3 shrink-0"
          style={{ borderColor: 'var(--pf-border)', backgroundColor: 'var(--pf-bg-subtle)' }}
        >
          <div className="flex items-center gap-3 min-w-0">
            <div
              className="w-8 h-8 rounded-lg flex items-center justify-center shrink-0"
              style={{ backgroundColor: 'var(--pf-accent-soft)', color: 'var(--pf-accent)' }}
            >
              <Sparkles className="w-4 h-4" />
            </div>
            <div className="min-w-0">
              <h2 className="text-sm font-semibold truncate">从设计稿拆图元 · 精准 Asset 准备区</h2>
              <p className="text-[11px] truncate" style={{ color: 'var(--pf-text-muted)' }}>
                AI 粗拆 + 叠框微调 + 高清无损裁剪，为 Phase 1 生成提供精准组件（带入对话零污染共享库）
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2 shrink-0">
            <input
              ref={fileInputRef}
              type="file"
              accept="image/png,image/jpeg,image/webp"
              className="hidden"
              onChange={(e) => {
                const f = e.target.files?.[0]
                if (f) handleUploadFile(f)
                e.target.value = ''
              }}
            />
            <button
              type="button"
              onClick={() => fileInputRef.current?.click()}
              disabled={uploading || extracting || submittingAction !== null}
              className="pf-btn px-3 py-1.5 text-xs flex items-center gap-1.5 cursor-pointer disabled:opacity-45"
            >
              {uploading ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Upload className="w-3.5 h-3.5" />}
              <span>{imageInfo ? '重传设计稿' : '上传设计稿'}</span>
            </button>

            {extracting ? (
              <button
                type="button"
                onClick={() => extractAbortRef.current?.abort()}
                className="pf-pill-danger px-3 py-1.5 rounded-lg text-xs font-medium flex items-center gap-1.5 cursor-pointer"
              >
                <Square className="w-3 h-3 fill-current" />
                <span>停止识别 ({extractElapsedSec}s)</span>
              </button>
            ) : (
              <button
                type="button"
                onClick={handleAiExtract}
                disabled={!imageInfo || uploading || submittingAction !== null}
                className="pf-btn-primary px-3.5 py-1.5 text-xs font-medium flex items-center gap-1.5 cursor-pointer disabled:opacity-40"
              >
                <Sparkles className="w-3.5 h-3.5" />
                <span>AI 识别图元</span>
              </button>
            )}

            <button
              type="button"
              onClick={onClose}
              disabled={submittingAction !== null}
              className="p-1.5 rounded-lg hover:opacity-75 cursor-pointer"
              aria-label="关闭"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        {/* Data Notice & Canvas Toolbar */}
        <div
          className="px-5 py-2 border-b flex flex-wrap items-center justify-between gap-2 text-[11px] shrink-0"
          style={{ borderColor: 'var(--pf-divider)', color: 'var(--pf-text-muted)' }}
        >
          <div className="flex items-center gap-2 min-w-0">
            <Info className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--pf-accent)' }} />
            <span className="truncate">
              {imageInfo
                ? `当前正像: ${imageInfo.width}×${imageInfo.height}px · 识别时图片将发往个人密钥对应的模型网关`
                : '支持 PNG / JPG / WebP (≤ 5MB)；仅作为当前项目私有识别与无损裁切使用'}
            </span>
          </div>

          <div className="flex items-center gap-1.5 shrink-0">
            <button
              type="button"
              disabled={!imageInfo}
              onClick={() => setDrawMode((v) => !v)}
              className={`px-2.5 py-1 rounded text-[11px] flex items-center gap-1 border cursor-pointer disabled:opacity-40 ${
                drawMode ? 'pf-btn-primary border-transparent' : 'pf-btn'
              }`}
            >
              {drawMode ? <MousePointerClick className="w-3 h-3" /> : <Plus className="w-3 h-3" />}
              <span>{drawMode ? '拉框中 (在原图拖动)' : '手画框'}</span>
            </button>
            <button
              type="button"
              onClick={handleUndo}
              disabled={!undoStack.length}
              title="撤销"
              className="pf-btn p-1.5 cursor-pointer disabled:opacity-35"
            >
              <Undo2 className="w-3.5 h-3.5" />
            </button>
            <button
              type="button"
              onClick={handleRedo}
              disabled={!redoStack.length}
              title="重做"
              className="pf-btn p-1.5 cursor-pointer disabled:opacity-35"
            >
              <Redo2 className="w-3.5 h-3.5" />
            </button>
            <div className="w-px h-4 mx-1" style={{ backgroundColor: 'var(--pf-divider)' }} />
            <button
              type="button"
              disabled={!imageInfo}
              onClick={() => setZoom((z) => Math.max(0.4, Number((z - 0.15).toFixed(2))))}
              className="pf-btn p-1.5 cursor-pointer disabled:opacity-35"
            >
              <ZoomOut className="w-3.5 h-3.5" />
            </button>
            <span className="font-mono w-10 text-center tabular-nums">{Math.round(zoom * 100)}%</span>
            <button
              type="button"
              disabled={!imageInfo}
              onClick={() => setZoom((z) => Math.min(2.2, Number((z + 0.15).toFixed(2))))}
              className="pf-btn p-1.5 cursor-pointer disabled:opacity-35"
            >
              <ZoomIn className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>

        {extractWarnings.length > 0 && (
          <div className="px-5 py-1.5 text-[11px] pf-pill-warn border-b" style={{ borderColor: 'var(--pf-divider)' }}>
            提示：{extractWarnings.join('；')}
          </div>
        )}

        {/* 3-Pane Body */}
        <div className="flex-1 min-h-0 grid grid-cols-[240px_minmax(0,1fr)_310px]">
          {/* Left: Component List */}
          <aside
            className="border-r flex flex-col min-h-0"
            style={{ borderColor: 'var(--pf-border)', backgroundColor: 'var(--pf-bg-subtle)' }}
          >
            <div
              className="px-3 py-2 border-b flex items-center justify-between text-xs shrink-0"
              style={{ borderColor: 'var(--pf-divider)' }}
            >
              <span className="font-medium">候选图元 ({nodes.length})</span>
              <div className="flex items-center gap-2 text-[11px]">
                <button
                  type="button"
                  disabled={!nodes.length}
                  onClick={() => commitNodes(nodes.map((n) => ({ ...n, checked: true })), true)}
                  className="hover:underline cursor-pointer disabled:opacity-40"
                  style={{ color: 'var(--pf-accent)' }}
                >
                  全选
                </button>
                <button
                  type="button"
                  disabled={!nodes.length}
                  onClick={() => commitNodes(nodes.map((n) => ({ ...n, checked: false })), true)}
                  className="hover:underline cursor-pointer disabled:opacity-40"
                  style={{ color: 'var(--pf-text-muted)' }}
                >
                  清空
                </button>
              </div>
            </div>

            <div className="flex-1 overflow-y-auto p-2 space-y-1.5">
              {nodes.length === 0 ? (
                <div className="p-4 text-center text-[11px] leading-relaxed" style={{ color: 'var(--pf-text-muted)' }}>
                  {imageInfo
                    ? '点击上方「AI 识别图元」自动拆解，或点「+ 手画框」直接在原图框选。'
                    : '请先上传一张静态设计稿 (PNG / JPG / WebP)。'}
                </div>
              ) : (
                nodes.map((node, idx) => {
                  const active = node.temp_id === selectedId
                  return (
                    <div
                      key={node.temp_id}
                      onClick={() => setSelectedId(node.temp_id)}
                      className={`p-2 rounded-lg border text-xs flex items-start gap-2 cursor-pointer transition ${
                        active ? 'ring-1' : ''
                      }`}
                      style={{
                        backgroundColor: active ? 'var(--pf-accent-soft)' : 'var(--pf-bg-panel)',
                        borderColor: active ? 'var(--pf-accent)' : 'var(--pf-border)',
                      }}
                    >
                      <input
                        type="checkbox"
                        checked={node.checked}
                        onClick={(e) => e.stopPropagation()}
                        onChange={(e) =>
                          commitNodes(
                            nodes.map((x) =>
                              x.temp_id === node.temp_id ? { ...x, checked: e.target.checked } : x,
                            ),
                            false,
                          )
                        }
                        className="mt-0.5 cursor-pointer"
                      />
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center justify-between gap-1">
                          <span className="font-medium truncate">
                            {idx + 1}. {node.name}
                          </span>
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation()
                              deleteNode(node.temp_id)
                            }}
                            className="p-0.5 rounded hover:opacity-75 shrink-0 cursor-pointer"
                            title="删除"
                          >
                            <Trash2 className="w-3 h-3" />
                          </button>
                        </div>
                        <div className="flex items-center gap-1.5 mt-1 text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>
                          <span className="font-mono">
                            {node.rect.w}×{node.rect.h}
                          </span>
                          <span>·</span>
                          <span>
                            {node.linkedElementId ? '已关联共享图元' : node.origin === 'ai' ? 'AI' : '手工'}
                          </span>
                        </div>
                      </div>
                    </div>
                  )
                })
              )}
            </div>
          </aside>

          {/* Center: Interactive Overlay Canvas */}
          <main
            className="overflow-auto p-4 flex items-start justify-center relative"
            style={{ backgroundColor: 'var(--pf-bg-canvas)' }}
          >
            {!imageInfo ? (
              <div
                onClick={() => fileInputRef.current?.click()}
                onDragOver={(e) => e.preventDefault()}
                onDrop={(e) => {
                  e.preventDefault()
                  const f = e.dataTransfer.files?.[0]
                  if (f) handleUploadFile(f)
                }}
                className="m-auto w-full max-w-md rounded-2xl border-2 border-dashed p-10 flex flex-col items-center justify-center gap-3 text-center cursor-pointer transition"
                style={{ borderColor: 'var(--pf-border-strong)', backgroundColor: 'var(--pf-bg-panel)' }}
              >
                <div
                  className="w-12 h-12 rounded-xl flex items-center justify-center"
                  style={{ backgroundColor: 'var(--pf-accent-soft)', color: 'var(--pf-accent)' }}
                >
                  <Upload className="w-6 h-6" />
                </div>
                <div className="text-sm font-medium">拖入或点击上传静态设计稿</div>
                <div className="text-xs leading-relaxed" style={{ color: 'var(--pf-text-muted)' }}>
                  支持 PNG / JPG / WebP（≤ 5 MB，自动正向归一化）
                  <br />
                  拆解出的高清图元可直接带入对话生成 Demo
                </div>
              </div>
            ) : (
              <div
                className="relative shadow-xl border select-none"
                style={{
                  width: `${Math.round(zoom * 100)}%`,
                  maxWidth: `${Math.round(imageInfo.width * zoom)}px`,
                  borderColor: 'var(--pf-border)',
                }}
              >
                <svg
                  ref={svgRef}
                  viewBox={`0 0 ${imageInfo.width} ${imageInfo.height}`}
                  className={`w-full h-auto block ${drawMode ? 'cursor-crosshair' : 'cursor-default'}`}
                  onPointerDown={(e) => {
                    if (!drawMode) return
                    e.preventDefault()
                    const pt = toCanvasPoint(e.clientX, e.clientY)
                    setDragState({
                      kind: 'draw',
                      startX: pt.x,
                      startY: pt.y,
                      currX: pt.x,
                      currY: pt.y,
                    })
                  }}
                >
                  <image href={imageInfo.image_url} x={0} y={0} width={imageInfo.width} height={imageInfo.height} />

                  {nodes.map((node, idx) => {
                    const isSel = node.temp_id === selectedId
                    const strokeColor = node.linkedElementId
                      ? '#10b981'
                      : isSel
                        ? '#6366f1'
                        : node.checked
                          ? '#0ea5e9'
                          : '#94a3b8'
                    const { x, y, w, h } = node.rect
                    const handleSize = Math.max(8, Math.round(Math.min(imageInfo.width, imageInfo.height) * 0.009))
                    const handles: Array<{
                      h: 'nw' | 'n' | 'ne' | 'e' | 'se' | 's' | 'sw' | 'w'
                      hx: number
                      hy: number
                    }> = [
                      { h: 'nw', hx: x, hy: y },
                      { h: 'n', hx: x + w / 2, hy: y },
                      { h: 'ne', hx: x + w, hy: y },
                      { h: 'e', hx: x + w, hy: y + h / 2 },
                      { h: 'se', hx: x + w, hy: y + h },
                      { h: 's', hx: x + w / 2, hy: y + h },
                      { h: 'sw', hx: x, hy: y + h },
                      { h: 'w', hx: x, hy: y + h / 2 },
                    ]

                    return (
                      <g key={node.temp_id}>
                        <rect
                          x={x}
                          y={y}
                          width={w}
                          height={h}
                          fill={isSel ? 'rgba(99,102,241,0.14)' : 'rgba(14,165,233,0.06)'}
                          stroke={strokeColor}
                          strokeWidth={isSel ? 2.5 : 1.5}
                          strokeDasharray={node.checked ? undefined : '5 4'}
                          vectorEffect="non-scaling-stroke"
                          className={drawMode ? 'pointer-events-none' : 'cursor-move'}
                          onPointerDown={(e) => {
                            if (drawMode) return
                            e.stopPropagation()
                            setSelectedId(node.temp_id)
                            snapshotBeforeDragRef.current = nodes
                            const pt = toCanvasPoint(e.clientX, e.clientY)
                            setDragState({
                              kind: 'move',
                              id: node.temp_id,
                              startX: pt.x,
                              startY: pt.y,
                              origRect: { ...node.rect },
                            })
                          }}
                        />
                        <text
                          x={x + 4}
                          y={Math.max(14, y - 4)}
                          fontSize={Math.max(12, Math.round(imageInfo.width * 0.011))}
                          fill={strokeColor}
                          fontWeight="600"
                          className="pointer-events-none"
                        >
                          {isSel ? `#${idx + 1} ${node.name}` : `#${idx + 1}`}
                        </text>

                        {isSel &&
                          !drawMode &&
                          handles.map((item) => (
                            <rect
                              key={item.h}
                              x={item.hx - handleSize / 2}
                              y={item.hy - handleSize / 2}
                              width={handleSize}
                              height={handleSize}
                              fill="#ffffff"
                              stroke={strokeColor}
                              strokeWidth={1.5}
                              vectorEffect="non-scaling-stroke"
                              style={{ cursor: `${item.h}-resize` }}
                              onPointerDown={(e) => {
                                e.stopPropagation()
                                snapshotBeforeDragRef.current = nodes
                                const pt = toCanvasPoint(e.clientX, e.clientY)
                                setDragState({
                                  kind: 'resize',
                                  id: node.temp_id,
                                  handle: item.h,
                                  startX: pt.x,
                                  startY: pt.y,
                                  origRect: { ...node.rect },
                                })
                              }}
                            />
                          ))}
                      </g>
                    )
                  })}

                  {draftDrawRect && (
                    <rect
                      x={draftDrawRect.x}
                      y={draftDrawRect.y}
                      width={draftDrawRect.w}
                      height={draftDrawRect.h}
                      fill="rgba(99,102,241,0.18)"
                      stroke="#6366f1"
                      strokeWidth={2}
                      strokeDasharray="4 3"
                      vectorEffect="non-scaling-stroke"
                    />
                  )}
                </svg>
              </div>
            )}
          </main>

          {/* Right: 5 Standardized Properties & Explicit Shared Element Link */}
          <aside
            className="border-l flex flex-col min-h-0"
            style={{ borderColor: 'var(--pf-border)', backgroundColor: 'var(--pf-bg-panel)' }}
          >
            <div
              className="px-3.5 py-2.5 border-b text-xs font-medium shrink-0"
              style={{ borderColor: 'var(--pf-divider)' }}
            >
              图元属性与共享库关联
            </div>

            {!selectedNode || !imageInfo ? (
              <div className="p-5 text-xs leading-relaxed" style={{ color: 'var(--pf-text-muted)' }}>
                点击画布中的框或左侧列表项，即可编辑「名字 / 外观 / 效果 / 交互 / Size」，或关联替换成共享库已有图元。
              </div>
            ) : (
              <div className="flex-1 overflow-y-auto p-3.5 space-y-3 text-xs">
                {/* Preview & Coordinates */}
                <div
                  className="p-2.5 rounded-xl border space-y-2"
                  style={{ borderColor: 'var(--pf-border)', backgroundColor: 'var(--pf-bg-subtle)' }}
                >
                  <div className="flex items-center justify-between text-[11px]" style={{ color: 'var(--pf-text-muted)' }}>
                    <span>原图定位与基础 Size (px)</span>
                    <span className="font-mono">
                      ({selectedNode.rect.x}, {selectedNode.rect.y})
                    </span>
                  </div>
                  <div className="grid grid-cols-4 gap-1.5">
                    {(['x', 'y', 'w', 'h'] as const).map((k) => (
                      <label key={k} className="space-y-0.5 text-[10px]">
                        <span className="uppercase" style={{ color: 'var(--pf-text-muted)' }}>
                          {k}
                        </span>
                        <input
                          type="number"
                          value={selectedNode.rect[k]}
                          onChange={(e) => {
                            const val = Number(e.target.value)
                            if (!Number.isFinite(val)) return
                            const nextRect = { ...selectedNode.rect, [k]: val }
                            updateSelectedNode(
                              {
                                rect: nextRect,
                                base_width: k === 'w' ? Math.max(4, Math.round(val)) : selectedNode.base_width,
                                base_height: k === 'h' ? Math.max(4, Math.round(val)) : selectedNode.base_height,
                              },
                              true,
                            )
                          }}
                          className="pf-input w-full px-1.5 py-1 text-[11px] font-mono rounded"
                        />
                      </label>
                    ))}
                  </div>
                </div>

                {/* Linked Shared Element */}
                <div
                  className="p-2.5 rounded-xl border space-y-2"
                  style={{ borderColor: 'var(--pf-border)' }}
                >
                  <div className="flex items-center justify-between">
                    <span className="font-medium flex items-center gap-1 text-[11px]">
                      <Link2 className="w-3.5 h-3.5" style={{ color: 'var(--pf-accent)' }} />
                      显式关联共享图元
                    </span>
                    {selectedNode.linkedElementId && (
                      <button
                        type="button"
                        onClick={() => updateSelectedNode({ linkedElementId: null }, true)}
                        className="text-[11px] hover:underline cursor-pointer"
                        style={{ color: 'var(--pf-danger-text)' }}
                      >
                        取消关联
                      </button>
                    )}
                  </div>

                  {selectedNode.linkedElementId ? (
                    (() => {
                      const linked = sharedElements.find((s) => s.id === selectedNode.linkedElementId)
                      return linked ? (
                        <div className="flex items-center gap-2 p-2 rounded-lg pf-pill-success">
                          <img src={linked.image_url} alt={linked.name} className="w-10 h-10 rounded object-cover shrink-0" />
                          <div className="min-w-0">
                            <div className="font-medium truncate">{linked.name}</div>
                            <div className="text-[10px] opacity-80 truncate">{linked.category} · 复用共享库定义</div>
                          </div>
                        </div>
                      ) : null
                    })()
                  ) : (
                    <>
                      <div className="relative">
                        <Search className="w-3 h-3 absolute left-2 top-1/2 -translate-y-1/2 opacity-50" />
                        <input
                          value={sharedQuery}
                          onChange={(e) => setSharedQuery(e.target.value)}
                          placeholder="搜现有图元直接替换该块..."
                          className="pf-input w-full pl-6 pr-2 py-1 text-[11px] rounded"
                        />
                      </div>
                      <div className="max-h-28 overflow-y-auto space-y-1">
                        {filteredShared.map((el) => (
                          <button
                            key={el.id}
                            type="button"
                            onClick={() =>
                              updateSelectedNode(
                                {
                                  linkedElementId: el.id,
                                  name: el.name,
                                  category: el.category,
                                  appearance_desc: el.appearance_desc || el.purpose || el.description,
                                  effect_desc: el.effect_desc || '',
                                  interaction_desc: el.interaction_desc || el.behavior || '',
                                },
                                true,
                              )
                            }
                            className="w-full p-1.5 rounded border text-left flex items-center gap-2 hover:opacity-85 cursor-pointer"
                            style={{ borderColor: 'var(--pf-divider)' }}
                          >
                            <img src={el.image_url} alt={el.name} className="w-7 h-7 rounded object-cover shrink-0" />
                            <div className="min-w-0 flex-1">
                              <div className="text-[11px] font-medium truncate">{el.name}</div>
                              <div className="text-[10px] truncate" style={{ color: 'var(--pf-text-muted)' }}>
                                {el.category}
                              </div>
                            </div>
                            <Check className="w-3 h-3 shrink-0 opacity-60" />
                          </button>
                        ))}
                      </div>
                    </>
                  )}
                </div>

                {/* 5 Standardized Attributes */}
                <label className="block space-y-1">
                  <span className="text-[11px] font-medium">1. 组件名字 *</span>
                  <input
                    value={selectedNode.name}
                    maxLength={60}
                    onChange={(e) => updateSelectedNode({ name: e.target.value })}
                    className="pf-input w-full px-2.5 py-1.5 text-xs rounded-lg"
                  />
                </label>

                <label className="block space-y-1">
                  <span className="text-[11px] font-medium">控件分类</span>
                  <select
                    value={selectedNode.category}
                    onChange={(e) => updateSelectedNode({ category: e.target.value })}
                    className="pf-input w-full px-2.5 py-1.5 text-xs rounded-lg"
                  >
                    {CATEGORIES.map((c) => (
                      <option key={c} value={c}>
                        {c}
                      </option>
                    ))}
                  </select>
                </label>

                <label className="block space-y-1">
                  <span className="text-[11px] font-medium">2. 长相 / 外观描述</span>
                  <textarea
                    rows={2}
                    maxLength={600}
                    value={selectedNode.appearance_desc}
                    onChange={(e) => updateSelectedNode({ appearance_desc: e.target.value })}
                    placeholder="描述底色、边框、圆角、排版结构..."
                    className="pf-input w-full px-2.5 py-1.5 text-xs rounded-lg resize-none"
                  />
                </label>

                <label className="block space-y-1">
                  <span className="text-[11px] font-medium">3. 视觉效果（悬停/选中/阴影等）</span>
                  <textarea
                    rows={2}
                    maxLength={600}
                    value={selectedNode.effect_desc}
                    onChange={(e) => updateSelectedNode({ effect_desc: e.target.value })}
                    placeholder="例如：悬停高亮边框、激活态浅蓝底..."
                    className="pf-input w-full px-2.5 py-1.5 text-xs rounded-lg resize-none"
                  />
                </label>

                <label className="block space-y-1">
                  <span className="text-[11px] font-medium">4. 交互方式（点击/筛选/弹窗等）</span>
                  <textarea
                    rows={2}
                    maxLength={600}
                    value={selectedNode.interaction_desc}
                    onChange={(e) => updateSelectedNode({ interaction_desc: e.target.value })}
                    placeholder="例如：点击展开详情抽屉、输入关键词实时过滤..."
                    className="pf-input w-full px-2.5 py-1.5 text-xs rounded-lg resize-none"
                  />
                </label>

                <div className="grid grid-cols-2 gap-2">
                  <label className="block space-y-1">
                    <span className="text-[11px] font-medium">5. 基础宽 (px)</span>
                    <input
                      type="number"
                      min={1}
                      max={8192}
                      value={selectedNode.base_width}
                      onChange={(e) =>
                        updateSelectedNode({ base_width: Math.max(1, Math.round(Number(e.target.value) || 1)) })
                      }
                      className="pf-input w-full px-2 py-1 text-xs font-mono rounded-lg"
                    />
                  </label>
                  <label className="block space-y-1">
                    <span className="text-[11px] font-medium">基础高 (px)</span>
                    <input
                      type="number"
                      min={1}
                      max={8192}
                      value={selectedNode.base_height}
                      onChange={(e) =>
                        updateSelectedNode({ base_height: Math.max(1, Math.round(Number(e.target.value) || 1)) })
                      }
                      className="pf-input w-full px-2 py-1 text-xs font-mono rounded-lg"
                    />
                  </label>
                </div>
              </div>
            )}
          </aside>
        </div>

        {/* Footer: Dual Isolated Exits */}
        <div
          className="px-5 py-3 border-t flex flex-wrap items-center justify-between gap-3 shrink-0"
          style={{ borderColor: 'var(--pf-border)', backgroundColor: 'var(--pf-bg-subtle)' }}
        >
          <div className="text-xs flex items-center gap-2" style={{ color: 'var(--pf-text-muted)' }}>
            <CheckSquare className="w-3.5 h-3.5" style={{ color: 'var(--pf-accent)' }} />
            <span>
              已勾选 <strong style={{ color: checkedCount > 12 ? 'var(--pf-danger-text)' : undefined }}>{checkedCount}</strong> / 12 个图元（带入对话只作为本项目私有 Asset，不会污染团队共享库）
            </span>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={handlePromoteSelected}
              disabled={!imageInfo || checkedCount === 0 || submittingAction !== null}
              className="pf-btn px-3.5 py-2 text-xs flex items-center gap-1.5 cursor-pointer disabled:opacity-40"
            >
              {submittingAction === 'promote' ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Blocks className="w-3.5 h-3.5" style={{ color: 'var(--pf-accent)' }} />
              )}
              <span>精选存入共享图元库</span>
            </button>

            <button
              type="button"
              onClick={handleBringToChat}
              disabled={!imageInfo || checkedCount === 0 || submittingAction !== null}
              className="pf-btn-primary px-4 py-2 text-xs font-medium flex items-center gap-1.5 cursor-pointer disabled:opacity-40"
            >
              {submittingAction === 'chat' ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Sparkles className="w-3.5 h-3.5" />
              )}
              <span>带入本次对话生成 ({checkedCount})</span>
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
