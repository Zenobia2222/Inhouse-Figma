import React, { useEffect, useMemo, useRef, useState } from 'react'
import {
  Blocks,
  Check,
  ChevronDown,
  ChevronRight,
  Info,
  Images,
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
import { useDeconstructJob } from '../hooks/useDeconstructJob'
import type {
  CroppedAssetOut,
  CropRect,
  DeconstructImageOut,
  ElementKind,
  SharedElement,
  SharedPlacement,
} from '../types'
import {
  clampRect,
  createDeconstructModalSession,
  mapExtractResultToNodes,
  type DeconstructModalSession,
  type EditableDeconstructNode,
} from '../utils/deconstructNodes'

interface DesignDeconstructModalProps {
  open: boolean
  projectId: string | null
  sharedElements: SharedElement[]
  initialLibraryRef?: {
    source_hash: string
    image_url: string
    width: number
    height: number
    name: string
    design_asset_id: string
    design_version_id: string
    design_version_num: number
    version_label?: string
  } | null
  onOpenDesignLibraryPick?: () => void
  onClose: () => void
  onBringToChat: (payload: {
    privateAssets: CroppedAssetOut[]
    sharedElements: SharedElement[]
    sharedPlacements: SharedPlacement[]
    referenceImageHash: string
    referenceImageUrl: string
    referenceWidth: number
    referenceHeight: number
    designAssetId?: string | null
    designVersionId?: string | null
    designVersionNum?: number | null
    designName?: string | null
    versionLabel?: string | null
  }) => void
  onSharedElementsUpdated: () => Promise<void> | void
  onOpenByokModal: () => void
  onToast: (msg: string, tone?: 'info' | 'success' | 'error') => void
}

const CATEGORIES = ['临床场景', '检索控件', '状态筛选', '数据展示', '详情交互', '表单输入', '操作反馈', '导航布局', '设计稿拆解', '通用控件']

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
    autoMatched: false,
    element_kind: 'control',
    matched_element_kind: null,
  }
}

export const DesignDeconstructModal: React.FC<DesignDeconstructModalProps> = ({
  open,
  projectId,
  sharedElements,
  initialLibraryRef,
  onOpenDesignLibraryPick,
  onClose,
  onBringToChat,
  onSharedElementsUpdated,
  onOpenByokModal,
  onToast,
}) => {
  const [imageInfo, setImageInfo] = useState<DeconstructImageOut | null>(null)
  const [sourceMeta, setSourceMeta] = useState<{
    design_asset_id: string
    design_version_id: string
    design_version_num: number
    name: string
    version_label?: string
  } | null>(null)
  const [nodes, setNodes] = useState<EditableDeconstructNode[]>([])
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [undoStack, setUndoStack] = useState<EditableDeconstructNode[][]>([])
  const [redoStack, setRedoStack] = useState<EditableDeconstructNode[][]>([])

  const [drawMode, setDrawMode] = useState(false)
  const [zoom, setZoom] = useState(1)
  const [uploading, setUploading] = useState(false)
  const [extractWarnings, setExtractWarnings] = useState<string[]>([])
  const [extractEmptyOk, setExtractEmptyOk] = useState(false)
  const [submittingAction, setSubmittingAction] = useState<'chat' | 'promote' | null>(null)

  const [sharedQuery, setSharedQuery] = useState('')
  const [showGreenDesc, setShowGreenDesc] = useState(false)
  const [showLinkPicker, setShowLinkPicker] = useState(false)
  const [showMoreProps, setShowMoreProps] = useState(false)
  const [dragState, setDragState] = useState<DragState | null>(null)
  const [draftDrawRect, setDraftDrawRect] = useState<CropRect | null>(null)

  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const svgRef = useRef<SVGSVGElement | null>(null)
  const canvasMainRef = useRef<HTMLElement | null>(null)
  const listItemRefs = useRef<Record<string, HTMLDivElement | null>>({})
  const snapshotBeforeDragRef = useRef<EditableDeconstructNode[] | null>(null)
  const dragBumpedRef = useRef(false)
  const modalSessionRef = useRef<DeconstructModalSession | null>(null)
  if (!modalSessionRef.current) {
    modalSessionRef.current = createDeconstructModalSession()
  }
  const liveContextRef = useRef({
    open,
    projectId,
    sourceHash: imageInfo?.source_hash ?? null,
  })
  liveContextRef.current = {
    open,
    projectId,
    sourceHash: imageInfo?.source_hash ?? null,
  }

  const commitNodes = (
    next: EditableDeconstructNode[],
    recordHistory = true,
    markManualEdit = true,
  ) => {
    if (markManualEdit) {
      modalSessionRef.current?.markEdit()
    }
    if (recordHistory) {
      setUndoStack((prev) => [...prev.slice(-29), nodes])
      setRedoStack([])
    }
    setNodes(next)
  }

  const {
    extracting,
    connectionState,
    progressSteps,
    currentStageLabel,
    elapsedSec: extractElapsedSec,
    startExtract,
    cancelExtract,
  } = useDeconstructJob({
    open,
    projectId,
    sourceHash: imageInfo?.source_hash ?? null,
    getLocalEditVersion: () => modalSessionRef.current?.getEditVersion() ?? 0,
    onResult: (res) => {
      if (!imageInfo) return
      const { nodes: mapped, autoHitCount, privateCount } = mapExtractResultToNodes(
        res,
        imageInfo,
        sharedElements,
      )
      commitNodes(mapped, nodes.length > 0, false)
      setSelectedId(mapped[0]?.temp_id ?? null)
      setExtractWarnings(res.warnings || [])
      setExtractEmptyOk(mapped.length === 0)
      onToast(
        mapped.length === 0
          ? `当前设计稿无需裁切独立视觉素材，可直接点击「带入对话并进入demo制作」整图 1:1 还原 (${(res.latency_ms / 1000).toFixed(1)}s)`
          : `识别出 ${mapped.length} 个视觉资产（共享 ${autoHitCount}，勾选私有贴图 ${privateCount}，可调整） (${(res.latency_ms / 1000).toFixed(1)}s${res.repaired ? ' · 含结构修复' : ''})`,
        'success',
      )
    },
    onSkippedDueToLocalEdit: (res) => {
      onToast(
        `后台拆解已完成（识别 ${res.items.length} 项），因拆解期间您已手动编辑画布，已保留您的手工标注未覆盖`,
        'info',
      )
    },
    onError: (msg) => {
      if (msg.includes('API_KEY_REQUIRED')) {
        onToast('请先配置您的个人 API Key 后再使用图元拆解，或直接切换「手画框」标注', 'error')
        onOpenByokModal()
      } else {
        onToast(`${msg}（可直接点「+ 手画框」兜底）`, 'error')
      }
    },
    onCancelled: () => {
      onToast('已停止识别并终止后台拆解任务', 'info')
    },
  })

  const scrollListToNode = (tempId: string) => {
    window.requestAnimationFrame(() => {
      listItemRefs.current[tempId]?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
    })
  }

  const scrollCanvasToNode = (node: EditableDeconstructNode) => {
    const mainEl = canvasMainRef.current
    const svgEl = svgRef.current
    if (!mainEl || !svgEl || !imageInfo) return
    const svgRect = svgEl.getBoundingClientRect()
    if (svgRect.width <= 0 || svgRect.height <= 0) return
    const scaleX = svgRect.width / imageInfo.width
    const scaleY = svgRect.height / imageInfo.height
    const boxCenterX = (node.rect.x + node.rect.w / 2) * scaleX
    const boxCenterY = (node.rect.y + node.rect.h / 2) * scaleY
    const mainRect = mainEl.getBoundingClientRect()
    const svgOffsetLeft = svgRect.left - mainRect.left + mainEl.scrollLeft
    const svgOffsetTop = svgRect.top - mainRect.top + mainEl.scrollTop
    const targetLeft = Math.max(0, svgOffsetLeft + boxCenterX - mainEl.clientWidth / 2)
    const targetTop = Math.max(0, svgOffsetTop + boxCenterY - mainEl.clientHeight / 2)
    mainEl.scrollTo({ left: targetLeft, top: targetTop, behavior: 'smooth' })
  }

  useEffect(() => {
    setShowGreenDesc(false)
    setShowLinkPicker(false)
    setShowMoreProps(false)
  }, [selectedId])

  useEffect(() => {
    if (!open) {
      modalSessionRef.current?.resetSession()
      dragBumpedRef.current = false
      snapshotBeforeDragRef.current = null
      setUploading(false)
      setSubmittingAction(null)
      setDragState(null)
      setDraftDrawRect(null)
    } else if (initialLibraryRef) {
      modalSessionRef.current?.resetForImage()
      dragBumpedRef.current = false
      setUploading(false)
      setSubmittingAction(null)
      setImageInfo({
        raw_hash: initialLibraryRef.source_hash,
        source_hash: initialLibraryRef.source_hash,
        image_url: initialLibraryRef.image_url,
        width: initialLibraryRef.width,
        height: initialLibraryRef.height,
        size_bytes: 0,
      })
      setSourceMeta({
        design_asset_id: initialLibraryRef.design_asset_id,
        design_version_id: initialLibraryRef.design_version_id,
        design_version_num: initialLibraryRef.design_version_num,
        name: initialLibraryRef.name,
        version_label: initialLibraryRef.version_label,
      })
      setNodes([])
      setSelectedId(null)
      setUndoStack([])
      setRedoStack([])
      setExtractWarnings([])
      setExtractEmptyOk(false)
      setZoom(1)
    }
  }, [open, initialLibraryRef])

  useEffect(() => {
    modalSessionRef.current?.resetSession()
    dragBumpedRef.current = false
    snapshotBeforeDragRef.current = null
    setUploading(false)
    setSubmittingAction(null)
    setDragState(null)
    setDraftDrawRect(null)
  }, [projectId])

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

  const handleUndo = () => {
    if (!undoStack.length) return
    const previous = undoStack[undoStack.length - 1]
    modalSessionRef.current?.markEdit()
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
    modalSessionRef.current?.markEdit()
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
        if (!dragBumpedRef.current) {
          modalSessionRef.current?.markEdit()
          dragBumpedRef.current = true
        }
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

      if (
        !dragBumpedRef.current &&
        (nextRect.x !== orig.x ||
          nextRect.y !== orig.y ||
          nextRect.w !== orig.w ||
          nextRect.h !== orig.h)
      ) {
        modalSessionRef.current?.markEdit()
        dragBumpedRef.current = true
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
          if (!dragBumpedRef.current) {
            modalSessionRef.current?.markEdit()
          }
          setUndoStack((prev) => [...prev.slice(-29), before])
          setRedoStack([])
        }
      }
      dragBumpedRef.current = false
      snapshotBeforeDragRef.current = null
      setDragState(null)
    }

    const onCancel = () => {
      if (dragState.kind === 'draw') {
        setDraftDrawRect(null)
      } else if (snapshotBeforeDragRef.current) {
        setNodes(snapshotBeforeDragRef.current)
      }
      dragBumpedRef.current = false
      snapshotBeforeDragRef.current = null
      setDragState(null)
    }

    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
    window.addEventListener('pointercancel', onCancel)
    return () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
      window.removeEventListener('pointercancel', onCancel)
    }
    // Pointer drag handlers read latest render closures on drag/node state changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dragState, draftDrawRect, imageInfo, nodes])

  if (!open) return null

  const handleUploadFile = async (file: File) => {
    if (!projectId) {
      onToast('请先选择或创建项目后再拆解设计稿', 'error')
      return
    }
    const guard = modalSessionRef.current
    if (!guard) return
    const token = guard.beginUpload(projectId)
    setUploading(true)
    setExtractWarnings([])
    setExtractEmptyOk(false)
    try {
      const out = await api.uploadDeconstructImage(projectId, file)
      if (!guard.isUploadCurrent(token, liveContextRef.current)) return
      guard.resetForImage()
      dragBumpedRef.current = false
      setUploading(false)
      setSubmittingAction(null)
      setImageInfo(out)
      setSourceMeta(null)
      setNodes([])
      setSelectedId(null)
      setExtractEmptyOk(false)
      setUndoStack([])
      setRedoStack([])
      setZoom(1)
      onToast(`设计稿已安全归一化 (${out.width}×${out.height})，可点击「图元拆解」或直接手画框`, 'success')
    } catch (err) {
      if (!guard.isUploadCurrent(token, liveContextRef.current)) return
      onToast(err instanceof Error ? err.message : '设计稿上传失败', 'error')
    } finally {
      if (guard.isUploadRequestCurrent(token)) {
        setUploading(false)
      }
    }
  }

  const handleAiExtract = () => {
    if (!projectId || !imageInfo || extracting) return
    setExtractWarnings([])
    setExtractEmptyOk(false)
    startExtract()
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
    if (checked.length > 50) {
      onToast('单轮对话最多带入 50 个图元，请先精简勾选数量', 'error')
      return
    }

    const linkedShared: SharedElement[] = []
    const sharedPlacements: SharedPlacement[] = []
    const linkedKindItems: Array<{ element_id: string; element_kind: ElementKind }> = []
    const toCrop: EditableDeconstructNode[] = []
    for (const item of checked) {
      if (item.linkedElementId) {
        const found = sharedElements.find((s) => s.id === item.linkedElementId)
        if (found) {
          linkedShared.push(found)
          const { x, y, w, h } = clampRect(item.rect, imageInfo.width, imageInfo.height)
          sharedPlacements.push({
            appearance_desc: item.appearance_desc?.slice(0, 600),
            effect_desc: item.effect_desc?.slice(0, 600),
            instance_id: item.temp_id,
            element_id: found.id,
            element_kind: item.element_kind,
            bbox_rel: {
              x_pct: x * 100 / imageInfo.width,
              y_pct: y * 100 / imageInfo.height,
              w_pct: w * 100 / imageInfo.width,
              h_pct: h * 100 / imageInfo.height,
            },
          })
          linkedKindItems.push({
            element_id: found.id,
            element_kind: item.element_kind,
          })
          continue
        }
      }
      toCrop.push(item)
    }

    setSubmittingAction('chat')
    try {
      if (linkedKindItems.length > 0) {
        const fin = await api.finalizeDeconstructKinds(projectId, linkedKindItems)
        if (fin.finalized_ids.length > 0) {
          await onSharedElementsUpdated()
        }
      }
      let cropped: CroppedAssetOut[] = []
      if (toCrop.length > 0) {
        const res = await api.cropDeconstructItems(
          projectId,
          imageInfo.source_hash,
          toCrop.map(
            ({
              checked: _c,
              origin: _o,
              linkedElementId: _l,
              autoMatched: _a,
              matched_element_id: _mi,
              match_confidence: _mc,
              match_reason: _mr,
              matched_element_kind: _mk,
              ...rest
            }) => rest,
          ),
        )
        cropped = res.crops
      }
      onClose()
      onBringToChat({
        privateAssets: cropped,
        sharedElements: linkedShared,
        sharedPlacements,
        referenceImageHash: imageInfo.source_hash,
        referenceImageUrl: imageInfo.image_url,
        referenceWidth: imageInfo.width,
        referenceHeight: imageInfo.height,
        designAssetId: sourceMeta?.design_asset_id ?? null,
        designVersionId: sourceMeta?.design_version_id ?? null,
        designVersionNum: sourceMeta?.design_version_num ?? null,
        designName: sourceMeta?.name ?? null,
        versionLabel: sourceMeta?.version_label ?? null,
      })
    } catch (err) {
      onToast(err instanceof Error ? err.message : '裁切图元失败', 'error')
    } finally {
      setSubmittingAction(null)
    }
  }

  const handlePromoteSingleNode = async (node: EditableDeconstructNode) => {
    if (!projectId || !imageInfo || node.linkedElementId || uploading) return
    const guard = modalSessionRef.current
    if (!guard) return
    const token = guard.beginPromote(projectId, imageInfo.source_hash)
    setSubmittingAction('promote')
    try {
      const {
        checked: _c,
        origin: _o,
        linkedElementId: _l,
        autoMatched: _a,
        matched_element_id: _mi,
        match_confidence: _mc,
        match_reason: _mr,
        matched_element_kind: _mk,
        ...rest
      } = node
      const cropRes = await api.cropDeconstructItems(projectId, imageInfo.source_hash, [rest])
      if (!guard.isPromoteCurrent(token, liveContextRef.current)) return
      const crop = cropRes.crops[0]
      if (!crop) throw new Error('裁切图元失败')
      const promo = await api.promoteDeconstructCrop(projectId, {
        crop_hash: crop.crop_hash,
        name: crop.name,
        category: crop.category,
        appearance_desc: crop.appearance_desc,
        effect_desc: crop.effect_desc,
        interaction_desc: crop.interaction_desc,
        base_width: crop.base_width,
        base_height: crop.base_height,
        element_kind: node.element_kind,
      })
      if (!guard.isPromoteCurrent(token, liveContextRef.current)) return
      await onSharedElementsUpdated()
      if (!guard.isPromoteCurrent(token, liveContextRef.current)) return
      guard.markEdit()
      setNodes((prev) =>
        prev.map((n) =>
          n.temp_id === node.temp_id
            ? {
                ...n,
                linkedElementId: promo.id,
                autoMatched: false,
                checked: true,
                matched_element_kind: promo.element_kind ?? node.element_kind,
              }
            : n,
        ),
      )
      onToast(`「${promo.name}」已加入共享图元库`, 'success')
    } catch (err) {
      if (!guard.isPromoteCurrent(token, liveContextRef.current)) return
      onToast(err instanceof Error ? err.message : '加入共享图元库失败', 'error')
    } finally {
      if (guard.isPromoteRequestCurrent(token)) {
        setSubmittingAction(null)
      }
    }
  }

  const checkedCount = nodes.filter((n) => n.checked).length
  const checkedGreenCount = nodes.filter((n) => n.checked && Boolean(n.linkedElementId)).length
  const checkedPurpleCount = checkedCount - checkedGreenCount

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
              <h2 className="text-sm font-semibold truncate">拆解图元</h2>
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
                onClick={cancelExtract}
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
                <span>图元拆解</span>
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
            <span
              title="设计稿仅用于当前项目识别与裁切；点击图元拆解时图像将发往个人密钥对应的模型网关"
              className="inline-flex items-center cursor-help"
              style={{ color: 'var(--pf-accent)' }}
            >
              <Info className="w-3.5 h-3.5 shrink-0" />
            </span>
            <span className="truncate font-mono">
              {imageInfo ? `${imageInfo.width}×${imageInfo.height}` : 'PNG / JPG / WebP ≤ 20MB'}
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

        {extracting && (
          <div
            className="px-5 py-2 border-b flex flex-wrap items-center justify-between gap-2 text-[11px] shrink-0"
            style={{
              borderColor: 'var(--pf-divider)',
              backgroundColor: 'var(--pf-accent-soft)',
              color: 'var(--pf-text)',
            }}
          >
            <div className="flex items-center gap-2 min-w-0">
              <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" style={{ color: 'var(--pf-accent)' }} />
              <span className="font-medium truncate">
                {currentStageLabel || 'Codex 正在分析设计稿并裁切核验...'}
              </span>
              <span
                className="font-mono text-[10px] px-1.5 py-0.5 rounded shrink-0"
                style={{ backgroundColor: 'var(--pf-bg-panel)', color: 'var(--pf-text-muted)' }}
              >
                {extractElapsedSec}s
                {progressSteps.length > 0 ? ` · ${progressSteps.length} 步` : ''}
              </span>
              {connectionState === 'reconnecting' && (
                <span className="text-[10px] px-1.5 py-0.5 rounded pf-pill-warn shrink-0">
                  连接重连中...
                </span>
              )}
            </div>
            {progressSteps.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                {progressSteps.slice(-3).map((step) => (
                  <span
                    key={step.seq}
                    className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] border max-w-[200px] truncate"
                    style={{
                      borderColor: 'var(--pf-divider)',
                      backgroundColor: 'var(--pf-bg-panel)',
                      color: 'var(--pf-text-muted)',
                    }}
                  >
                    {step.status === 'completed' ? (
                      <Check className="w-2.5 h-2.5 shrink-0" style={{ color: '#10b981' }} />
                    ) : (
                      <span
                        className="w-1.5 h-1.5 rounded-full shrink-0"
                        style={{ backgroundColor: 'var(--pf-accent)' }}
                      />
                    )}
                    <span className="truncate">{step.label}</span>
                  </span>
                ))}
              </div>
            )}
          </div>
        )}

        {extractEmptyOk && nodes.length === 0 ? (
          <div className="px-5 py-1.5 text-[11px] pf-pill-success border-b" style={{ borderColor: 'var(--pf-divider)' }}>
            当前设计稿未检测到需裁切的纯视觉素材（按钮/表单/卡片将由下游直接用 HTML/CSS 还原），可直接点击右下角「带入对话并进入demo制作」预填整图 1:1 还原指令，检查后再发送，或点「+ 手画框」手动补充。
          </div>
        ) : (
          extractWarnings.length > 0 && (
            <div className="px-5 py-1.5 text-[11px] pf-pill-warn border-b" style={{ borderColor: 'var(--pf-divider)' }}>
              提示：{extractWarnings.join('；')}
            </div>
          )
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
                    ? '点击上方「图元拆解」自动拆解，或点「+ 手画框」直接在原图框选。'
                    : '请先上传一张静态设计稿 (PNG / JPG / WebP)。'}
                </div>
              ) : (
                nodes.map((node, idx) => {
                  const active = node.temp_id === selectedId
                  const isLinked = Boolean(node.linkedElementId)
                  const stateColor = isLinked ? '#10b981' : '#a855f7'
                  return (
                    <div
                      key={node.temp_id}
                      ref={(el) => {
                        listItemRefs.current[node.temp_id] = el
                      }}
                      onClick={() => {
                        setSelectedId(node.temp_id)
                        scrollCanvasToNode(node)
                      }}
                      className={`group p-2 rounded-lg text-xs flex items-center gap-2 cursor-pointer transition ${
                        isLinked ? 'border border-solid' : 'border border-dashed'
                      } ${active ? 'border-l-[3px] ring-2 shadow-md' : ''}`}
                      style={{
                        backgroundColor: active ? 'var(--pf-accent-soft)' : 'var(--pf-bg-panel)',
                        borderColor: stateColor,
                        borderLeftColor: active ? stateColor : undefined,
                        boxShadow: active ? `0 0 0 1px ${stateColor}55` : undefined,
                        opacity: active ? 1 : selectedId ? 0.72 : node.checked ? 1 : 0.78,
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
                        className="cursor-pointer shrink-0"
                      />
                      <div className="min-w-0 flex-1 flex items-center justify-between gap-1">
                        <span className="font-medium truncate">
                          {idx + 1}. {node.name}
                        </span>
                        <div className="flex items-center gap-1 shrink-0">
                          <span
                            className="text-[9px] px-1 py-0.2 rounded font-medium"
                            style={{
                              backgroundColor:
                                node.element_kind === 'texture'
                                  ? 'rgba(245,158,11,0.16)'
                                  : 'rgba(99,102,241,0.14)',
                              color: node.element_kind === 'texture' ? '#d97706' : 'var(--pf-accent)',
                            }}
                          >
                            {node.element_kind === 'texture' ? '贴图' : '控件'}
                          </span>
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation()
                              deleteNode(node.temp_id)
                            }}
                            className="p-0.5 rounded opacity-0 group-hover:opacity-100 hover:text-red-400 shrink-0 cursor-pointer transition"
                            title="删除"
                          >
                            <Trash2 className="w-3 h-3" />
                          </button>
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
            ref={canvasMainRef}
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
                  支持 PNG / JPG / WebP（≤ 20 MB，自动正向归一化）
                  <br />
                  拆解出的高清图元可直接带入对话生成 Demo
                </div>
                {onOpenDesignLibraryPick && (
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation()
                      onOpenDesignLibraryPick()
                    }}
                    className="pf-btn mt-2 px-3 py-1.5 text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer"
                  >
                    <Images className="w-3.5 h-3.5" style={{ color: 'var(--pf-accent)' }} />
                    从设计稿库选择
                  </button>
                )}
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

                  {nodes
                    .map((node, idx) => ({ node, idx }))
                    .sort((a, b) => Number(a.node.temp_id === selectedId) - Number(b.node.temp_id === selectedId))
                    .map(({ node, idx }) => {
                    const isSel = node.temp_id === selectedId
                    // Plan A color semantics: Green solid = linked to shared library; Purple dashed = new private crop
                    const isLinked = Boolean(node.linkedElementId)
                    const strokeColor = isLinked ? '#10b981' : '#a855f7'
                    const fillColor = isLinked
                      ? isSel
                        ? 'rgba(16,185,129,0.22)'
                        : 'rgba(16,185,129,0.05)'
                      : isSel
                        ? 'rgba(168,85,247,0.22)'
                        : 'rgba(168,85,247,0.05)'
                    const { x, y, w, h } = node.rect
                    const handleSize = Math.max(8, Math.round(Math.min(imageInfo.width, imageInfo.height) * 0.009))
                    const hasAnySelection = Boolean(selectedId)
                    const boxOpacity = isSel ? 1 : hasAnySelection ? (node.checked ? 0.42 : 0.25) : node.checked ? 0.92 : 0.45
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
                      <g
                        key={node.temp_id}
                        style={
                          isSel
                            ? { filter: `drop-shadow(0 0 6px ${strokeColor}aa)` }
                            : undefined
                        }
                      >
                        {isSel && (
                          <rect
                            x={x}
                            y={y}
                            width={w}
                            height={h}
                            fill="none"
                            stroke="#ffffff"
                            strokeWidth={4.2}
                            vectorEffect="non-scaling-stroke"
                            className="pointer-events-none"
                          />
                        )}
                        <rect
                          x={x}
                          y={y}
                          width={w}
                          height={h}
                          fill={fillColor}
                          stroke={strokeColor}
                          strokeWidth={isSel ? 2.5 : 1.4}
                          strokeDasharray={isSel ? undefined : isLinked ? undefined : '6 4'}
                          opacity={boxOpacity}
                          vectorEffect="non-scaling-stroke"
                          className={drawMode ? 'pointer-events-none' : 'cursor-move'}
                          onPointerDown={(e) => {
                            if (drawMode) return
                            e.stopPropagation()
                            setSelectedId(node.temp_id)
                            scrollListToNode(node.temp_id)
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
                        {isSel && (
                          <rect
                            x={x}
                            y={y}
                            width={w}
                            height={h}
                            fill="none"
                            stroke="#ffffff"
                            strokeWidth={1.5}
                            strokeDasharray="4 3"
                            vectorEffect="non-scaling-stroke"
                            className="pointer-events-none"
                          />
                        )}
                        {(() => {
                          const labelText = isSel ? `#${idx + 1} ${node.name}` : `#${idx + 1}`
                          const fontSize = Math.max(12, Math.round(imageInfo.width * 0.011))
                          const padX = Math.round(fontSize * 0.45)
                          const pillH = Math.round(fontSize * 1.45)
                          // Estimate width cleanly for CJK + ASCII characters
                          let charUnits = 0
                          for (let ci = 0; ci < labelText.length; ci += 1) {
                            charUnits += labelText.charCodeAt(ci) > 127 ? 1.05 : 0.62
                          }
                          const pillW = Math.round(charUnits * fontSize + padX * 2)
                          const pillY = Math.max(2, y - pillH - 2)
                          const pillFill = isLinked ? '#059669' : '#7c3aed'
                          return (
                            <g className="pointer-events-none">
                              <rect
                                x={x}
                                y={pillY}
                                width={pillW}
                                height={pillH}
                                rx={Math.max(3, Math.round(fontSize * 0.25))}
                                fill={pillFill}
                                opacity={isSel ? 1 : 0.92}
                              />
                              <text
                                x={x + padX}
                                y={pillY + Math.round(pillH * 0.74)}
                                fontSize={fontSize}
                                fill="#ffffff"
                                fontWeight="600"
                              >
                                {labelText}
                              </text>
                            </g>
                          )
                        })()}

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
                点选画布框或左侧条目编辑。
              </div>
            ) : selectedNode.linkedElementId ? (
              (() => {
                const linked = sharedElements.find((s) => s.id === selectedNode.linkedElementId)
                return (
                  <div className="flex-1 overflow-y-auto p-3.5 space-y-3 text-xs">
                    {/* Matched Shared Element Card (Done / Green) */}
                    <div className="p-2.5 rounded-xl border space-y-2.5" style={{ borderColor: '#10b981' }}>
                      <div className="flex items-center justify-between">
                        <span className="font-medium flex items-center gap-1 text-[11px]" style={{ color: '#10b981' }}>
                          <Link2 className="w-3.5 h-3.5" />
                          {selectedNode.autoMatched ? '已命中图元库' : '已关联图元库'}
                        </span>
                        {selectedNode.match_confidence && (
                          <span className="text-[10px] px-1.5 py-0.5 rounded pf-pill-success">
                            {selectedNode.match_confidence === 'high' ? '高置信' : '中置信'}
                          </span>
                        )}
                      </div>

                      {linked && (
                        <>
                          <div className="grid grid-cols-2 gap-1.5">
                            <div
                              className="rounded-lg border p-1.5 space-y-1"
                              style={{ borderColor: 'var(--pf-divider)', backgroundColor: 'var(--pf-bg-subtle)' }}
                            >
                              <div className="text-[10px] text-center" style={{ color: 'var(--pf-text-muted)' }}>
                                原图
                              </div>
                              <div className="h-14 w-full flex items-center justify-center overflow-hidden rounded bg-black/30">
                                <svg
                                  viewBox={`${selectedNode.rect.x} ${selectedNode.rect.y} ${Math.max(4, selectedNode.rect.w)} ${Math.max(4, selectedNode.rect.h)}`}
                                  className="max-h-full max-w-full"
                                  preserveAspectRatio="xMidYMid meet"
                                >
                                  <image
                                    href={imageInfo.image_url}
                                    x={0}
                                    y={0}
                                    width={imageInfo.width}
                                    height={imageInfo.height}
                                  />
                                </svg>
                              </div>
                            </div>
                            <div
                              className="rounded-lg border p-1.5 space-y-1"
                              style={{ borderColor: 'rgba(16,185,129,0.4)', backgroundColor: 'rgba(16,185,129,0.06)' }}
                            >
                              <div className="text-[10px] text-center font-medium" style={{ color: '#10b981' }}>
                                图元库
                              </div>
                              <div className="h-14 w-full flex items-center justify-center overflow-hidden rounded bg-black/30">
                                <img
                                  src={`${linked.image_url}?variant=thumb`}
                                  alt={linked.name}
                                  className="max-h-full max-w-full object-contain"
                                />
                              </div>
                            </div>
                          </div>

                          {selectedNode.match_reason && (
                            <div className="text-[10px] leading-snug" style={{ color: 'var(--pf-text-muted)' }}>
                              {selectedNode.match_reason}
                            </div>
                          )}
                        </>
                      )}

                      <button
                        type="button"
                        onClick={() =>
                          updateSelectedNode(
                            {
                              linkedElementId: null,
                              autoMatched: false,
                              matched_element_id: null,
                              matched_element_kind: null,
                              match_confidence: null,
                              match_reason: null,
                            },
                            true,
                          )
                        }
                        className="w-full py-1.5 px-2 rounded-lg border text-[11px] font-medium hover:opacity-85 cursor-pointer"
                        style={{
                          borderColor: 'var(--pf-danger-text)',
                          color: 'var(--pf-danger-text)',
                        }}
                      >
                        取消匹配
                      </button>
                    </div>

                    {/* Element Kind: Control vs Texture (never overwrites non-null library kind) */}
                    <div className="space-y-1.5">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-[11px] font-medium">图元类型</span>
                        {(linked?.element_kind || selectedNode.matched_element_kind) && (
                          <span className="text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>
                            库内已定型：{(linked?.element_kind || selectedNode.matched_element_kind) === 'texture' ? '贴图' : '控件'}
                          </span>
                        )}
                      </div>
                      <div className="pf-seg-track p-0.5 rounded-lg grid grid-cols-2 gap-0.5">
                        <button
                          type="button"
                          onClick={() => updateSelectedNode({ element_kind: 'control' }, true)}
                          className={`py-1 text-[11px] rounded-md cursor-pointer transition ${
                            selectedNode.element_kind === 'control' ? 'pf-seg-active font-medium' : 'pf-seg-idle'
                          }`}
                        >
                          控件
                        </button>
                        <button
                          type="button"
                          onClick={() => updateSelectedNode({ element_kind: 'texture' }, true)}
                          className={`py-1 text-[11px] rounded-md cursor-pointer transition ${
                            selectedNode.element_kind === 'texture' ? 'pf-seg-active font-medium' : 'pf-seg-idle'
                          }`}
                        >
                          贴图
                        </button>
                      </div>
                    </div>

                    {/* Read-only grayed name from library */}
                    <label className="block space-y-1">
                      <span className="text-[11px]" style={{ color: 'var(--pf-text-muted)' }}>
                        图元名称
                      </span>
                      <input
                        value={linked?.name || selectedNode.name}
                        disabled
                        className="pf-input w-full px-2.5 py-1.5 text-xs rounded-lg opacity-65 cursor-not-allowed"
                      />
                    </label>

                    {/* Collapsible read-only description */}
                    <div className="border-t pt-2" style={{ borderColor: 'var(--pf-divider)' }}>
                      <button
                        type="button"
                        onClick={() => setShowGreenDesc((v) => !v)}
                        className="w-full flex items-center justify-between text-[11px] py-1 cursor-pointer"
                        style={{ color: 'var(--pf-text-muted)' }}
                      >
                        <span>图元描述</span>
                        {showGreenDesc ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
                      </button>
                      {showGreenDesc && (
                        <div className="space-y-2 pt-1.5 opacity-65">
                          <textarea
                            rows={2}
                            disabled
                            value={linked?.appearance_desc || linked?.description || selectedNode.appearance_desc}
                            className="pf-input w-full px-2.5 py-1.5 text-xs rounded-lg resize-none cursor-not-allowed"
                          />
                          <textarea
                            rows={2}
                            disabled
                            value={linked?.interaction_desc || linked?.behavior || selectedNode.interaction_desc}
                            className="pf-input w-full px-2.5 py-1.5 text-xs rounded-lg resize-none cursor-not-allowed"
                          />
                        </div>
                      )}
                    </div>

                    {/* Collapsible coordinates & size at bottom */}
                    <div className="border-t pt-2" style={{ borderColor: 'var(--pf-divider)' }}>
                      <button
                        type="button"
                        onClick={() => setShowMoreProps((v) => !v)}
                        className="w-full flex items-center justify-between text-[11px] py-1 cursor-pointer"
                        style={{ color: 'var(--pf-text-muted)' }}
                      >
                        <span>坐标与尺寸</span>
                        {showMoreProps ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
                      </button>
                      {showMoreProps && (
                        <div className="grid grid-cols-4 gap-1.5 pt-1.5">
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
                      )}
                    </div>
                  </div>
                )
              })()
            ) : (
              <div className="flex-1 overflow-y-auto p-3.5 space-y-3 text-xs">
                {/* Purple / Todo box: Element Kind + Name + Appearance + Interaction + Promote */}
                <div className="space-y-1.5">
                  <span className="text-[11px] font-medium block">图元类型</span>
                  <div className="pf-seg-track p-0.5 rounded-lg grid grid-cols-2 gap-0.5">
                    <button
                      type="button"
                      onClick={() => updateSelectedNode({ element_kind: 'control' }, true)}
                      className={`py-1 text-[11px] rounded-md cursor-pointer transition ${
                        selectedNode.element_kind === 'control' ? 'pf-seg-active font-medium' : 'pf-seg-idle'
                      }`}
                    >
                      控件
                    </button>
                    <button
                      type="button"
                      onClick={() => updateSelectedNode({ element_kind: 'texture' }, true)}
                      className={`py-1 text-[11px] rounded-md cursor-pointer transition ${
                        selectedNode.element_kind === 'texture' ? 'pf-seg-active font-medium' : 'pf-seg-idle'
                      }`}
                    >
                      贴图
                    </button>
                  </div>
                </div>

                <label className="block space-y-1">
                  <span className="text-[11px] font-medium">组件名称</span>
                  <input
                    value={selectedNode.name}
                    maxLength={60}
                    onChange={(e) => updateSelectedNode({ name: e.target.value })}
                    className="pf-input w-full px-2.5 py-1.5 text-xs rounded-lg"
                  />
                </label>

                <label className="block space-y-1">
                  <span className="text-[11px] font-medium">外观描述</span>
                  <textarea
                    rows={2}
                    maxLength={600}
                    value={selectedNode.appearance_desc}
                    onChange={(e) => updateSelectedNode({ appearance_desc: e.target.value })}
                    placeholder="底色、边框、圆角、内部排版..."
                    className="pf-input w-full px-2.5 py-1.5 text-xs rounded-lg resize-none"
                  />
                </label>

                <label className="block space-y-1">
                  <span className="text-[11px] font-medium">交互描述</span>
                  <textarea
                    rows={2}
                    maxLength={600}
                    value={selectedNode.interaction_desc}
                    onChange={(e) => updateSelectedNode({ interaction_desc: e.target.value })}
                    placeholder="点击、输入、状态切换等交互..."
                    className="pf-input w-full px-2.5 py-1.5 text-xs rounded-lg resize-none"
                  />
                </label>

                <button
                  type="button"
                  disabled={submittingAction !== null || uploading}
                  onClick={() => handlePromoteSingleNode(selectedNode)}
                  className="w-full py-2 px-3 rounded-lg border text-xs font-medium flex items-center justify-center gap-1.5 hover:opacity-90 cursor-pointer disabled:opacity-45"
                  style={{
                    borderColor: '#10b981',
                    backgroundColor: 'rgba(16,185,129,0.1)',
                    color: '#10b981',
                  }}
                >
                  {submittingAction === 'promote' ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <Blocks className="w-3.5 h-3.5" />
                  )}
                  <span>加入图元库</span>
                </button>

                {/* Collapsible: Link existing shared element (manual remap / gap fill) */}
                <div className="border-t pt-2" style={{ borderColor: 'var(--pf-divider)' }}>
                  <button
                    type="button"
                    onClick={() => setShowLinkPicker((v) => !v)}
                    className="w-full flex items-center justify-between text-[11px] py-1 cursor-pointer"
                    style={{ color: 'var(--pf-text-muted)' }}
                  >
                    <span className="flex items-center gap-1">
                      <Link2 className="w-3 h-3" style={{ color: 'var(--pf-accent)' }} />
                      关联已有图元
                    </span>
                    {showLinkPicker ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
                  </button>
                  {showLinkPicker && (
                    <div className="space-y-2 pt-1.5">
                      <div className="relative">
                        <Search className="w-3 h-3 absolute left-2 top-1/2 -translate-y-1/2 opacity-50" />
                        <input
                          value={sharedQuery}
                          onChange={(e) => setSharedQuery(e.target.value)}
                          placeholder="搜索并替换为已有图元..."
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
                                  autoMatched: false,
                                  checked: true,
                                  match_confidence: null,
                                  match_reason: null,
                                  matched_element_kind: el.element_kind ?? null,
                                  ...(el.element_kind ? { element_kind: el.element_kind } : {}),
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
                            <img
                              src={`${el.image_url}?variant=thumb`}
                              alt={el.name}
                              className="w-7 h-7 rounded object-contain bg-black/25 shrink-0"
                            />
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
                    </div>
                  )}
                </div>

                {/* Collapsible: Category, Visual Effect, Coordinates & Size at bottom */}
                <div className="border-t pt-2" style={{ borderColor: 'var(--pf-divider)' }}>
                  <button
                    type="button"
                    onClick={() => setShowMoreProps((v) => !v)}
                    className="w-full flex items-center justify-between text-[11px] py-1 cursor-pointer"
                    style={{ color: 'var(--pf-text-muted)' }}
                  >
                    <span>更多属性与坐标</span>
                    {showMoreProps ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
                  </button>
                  {showMoreProps && (
                    <div className="space-y-2.5 pt-2">
                      <label className="block space-y-1">
                        <span className="text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>
                          分类
                        </span>
                        <select
                          value={selectedNode.category}
                          onChange={(e) => updateSelectedNode({ category: e.target.value })}
                          className="pf-input w-full px-2 py-1 text-xs rounded-lg"
                        >
                          {CATEGORIES.map((c) => (
                            <option
                              key={c}
                              value={c}
                              style={{ backgroundColor: 'var(--pf-bg-panel)', color: 'var(--pf-text)' }}
                            >
                              {c}
                            </option>
                          ))}
                        </select>
                      </label>

                      <label className="block space-y-1">
                        <span className="text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>
                          视觉效果
                        </span>
                        <textarea
                          rows={2}
                          maxLength={600}
                          value={selectedNode.effect_desc}
                          onChange={(e) => updateSelectedNode({ effect_desc: e.target.value })}
                          placeholder="悬停高亮、选中态等..."
                          className="pf-input w-full px-2 py-1 text-xs rounded-lg resize-none"
                        />
                      </label>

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

                      <div className="grid grid-cols-2 gap-2">
                        <label className="block space-y-0.5">
                          <span className="text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>
                            基础宽 (px)
                          </span>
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
                        <label className="block space-y-0.5">
                          <span className="text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>
                            基础高 (px)
                          </span>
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
                </div>
              </div>
            )}
          </aside>
        </div>

        {/* Footer: Single Primary Exit */}
        <div
          className="px-5 py-3 border-t flex flex-wrap items-center justify-between gap-3 shrink-0"
          style={{ borderColor: 'var(--pf-border)', backgroundColor: 'var(--pf-bg-subtle)' }}
        >
          <div className="text-xs flex items-center gap-3" style={{ color: 'var(--pf-text-muted)' }}>
            <span>已选 {checkedCount}</span>
            {checkedGreenCount > 0 && (
              <span className="inline-flex items-center gap-1" style={{ color: '#10b981' }}>
                <span className="w-2 h-2 rounded-full bg-[#10b981]" />
                {checkedGreenCount}
              </span>
            )}
            {checkedPurpleCount > 0 && (
              <span className="inline-flex items-center gap-1 font-medium" style={{ color: 'var(--pf-purple-text)' }}>
                <span className="w-2 h-2 rounded-full bg-[#7c3aed]" />
                {checkedPurpleCount}
              </span>
            )}
          </div>

          <button
            type="button"
            onClick={handleBringToChat}
            disabled={!imageInfo || submittingAction !== null}
            className="pf-btn-primary px-4 py-2 text-xs font-medium flex items-center gap-1.5 cursor-pointer disabled:opacity-40"
          >
            {submittingAction === 'chat' ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
            ) : (
              <Sparkles className="w-3.5 h-3.5" />
            )}
            <span>{checkedCount > 0 ? `带入对话并进入demo制作 (${checkedCount})` : '带入对话并进入demo制作'}</span>
          </button>
        </div>
      </div>
    </div>
  )
}
