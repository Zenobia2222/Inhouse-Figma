import { useRef, useState, type ComponentProps, type Dispatch, type SetStateAction } from 'react'
import { createPageSessionGuard } from '../utils/pageSession'
import { api } from '../api'
import type { DesignDeconstructModal } from '../components/DesignDeconstructModal'
import type { PickedLibraryDesign } from '../components/DesignLibraryModal'
import { loadV0DirectPrompt } from '../components/PromptConfigModal'
import type {
  AttachedReferenceDesign, CroppedAssetOut, MasterGoBundleOut, Project, ProjectDesign,
  ProjectPage, ProjectVersion, SelectedCanvasTarget, SharedElement,
} from '../types'
import type { useAppModals } from './useAppModals'
import type { useToast } from './useToast'

interface ReferenceDesignOptions {
  activeProjectId: string | null
  activeProject: Project | null
  activePage: ProjectPage | null
  effectivePageId: string | null
  projectDesigns: ProjectDesign[]
  versions: ProjectVersion[]
  promptDraft: string
  setPromptDraft: (value: string) => void
  setAttachedElements: Dispatch<SetStateAction<SharedElement[]>>
  setAttachedPrivateAssets: Dispatch<SetStateAction<CroppedAssetOut[]>>
  setSelectedCanvasTargets: (targets: SelectedCanvasTarget[]) => void
  setDeselectTargetSignal: (signal: { pf_id: string; seq: number }) => void
  applyAndPersistPageViewport: (pageId: string | null, width: number, height: number) => void
  modals: ReturnType<typeof useAppModals>
  toast: ReturnType<typeof useToast>['pushToast']
}

export function useReferenceDesigns({
  activeProjectId, activeProject, activePage, effectivePageId, projectDesigns, versions,
  promptDraft, setPromptDraft, setAttachedElements, setAttachedPrivateAssets,
  setSelectedCanvasTargets, setDeselectTargetSignal, applyAndPersistPageViewport, modals, toast,
}: ReferenceDesignOptions) {
  const { designLibraryMode, setDeconstructInitialRef, setDesignLibraryOpen, setDeconstructModalOpen } = modals
  const [activeMasterGoBundle, setActiveMasterGoBundle] = useState<MasterGoBundleOut | null>(null)
  const [recoverableMasterGoBundle, setRecoverableMasterGoBundle] = useState<MasterGoBundleOut | null>(null)
  const [referenceDesigns, setReferenceDesigns] = useState<AttachedReferenceDesign[]>([])
  const [genMode, setGenMode] = useState<'revise' | 'redesign'>('revise')
  const [uploadingTempRefCount, setUploadingTempRefCount] = useState(0)
  const [pageSession] = useState(createPageSessionGuard)
  const [uploadSession] = useState(createPageSessionGuard)
  const referenceDesignsRef = useRef<AttachedReferenceDesign[]>([])
  referenceDesignsRef.current = referenceDesigns

  const updateSharedSelection = (selected: SharedElement[]) => {
    const ids = new Set(selected.map(item => item.id))
    setAttachedElements(selected)
    setReferenceDesigns(current =>
      current.map(rd => ({
        ...rd,
        sharedElements: (rd.sharedElements || []).filter(item => ids.has(item.id)),
        sharedPlacements: (rd.sharedPlacements || []).filter(item => ids.has(item.element_id)),
      })),
    )
  }

  const canAttachDesign = Boolean(activePage && activePage.page_type !== 'flow' && !activeMasterGoBundle)
  const canAttachDesignRef = useRef(canAttachDesign)
  canAttachDesignRef.current = canAttachDesign

  const handleGenModeChange = (nextMode: 'revise' | 'redesign') => {
    setGenMode(nextMode)
  }

  const makeRefKey = (source: 'library' | 'temp', idOrHash: string) =>
    `${source}:${idOrHash}:${Date.now()}:${Math.random().toString(36).slice(2, 7)}`

  const bindMasterGoBundle = (bundle: MasterGoBundleOut): boolean => {
    if (referenceDesignsRef.current.length > 0) {
      if (!window.confirm('绑定 MasterGo 快照将清空当前已挂载的参考设计稿与拆解图元，确定继续吗？')) {
        return false
      }
    }
    uploadSession.advance()
    setActiveMasterGoBundle(bundle)
    setRecoverableMasterGoBundle(bundle)
    applyAndPersistPageViewport(effectivePageId, bundle.canvas_width, bundle.canvas_height)
    setAttachedElements([])
    setAttachedPrivateAssets([])
    setSelectedCanvasTargets([])
    setDeselectTargetSignal({ pf_id: '__ALL__', seq: Date.now() })
    setReferenceDesigns([])
    return true
  }

  const removeReferenceDesignCascade = (target: AttachedReferenceDesign, remaining: AttachedReferenceDesign[]) => {
    const keepPrivateHashes = new Set<string>()
    const keepSharedIds = new Set<string>()
    for (const rd of remaining) {
      for (const pa of rd.privateAssets || []) keepPrivateHashes.add(pa.crop_hash)
      for (const se of rd.sharedElements || []) keepSharedIds.add(se.id)
    }
    const removedPrivateHashes = new Set((target.privateAssets || []).map((pa) => pa.crop_hash))
    const removedSharedIds = new Set((target.sharedElements || []).map((se) => se.id))
    if (removedPrivateHashes.size > 0) {
      setAttachedPrivateAssets((prev) =>
        prev.filter((pa) => !removedPrivateHashes.has(pa.crop_hash) || keepPrivateHashes.has(pa.crop_hash)),
      )
    }
    if (removedSharedIds.size > 0) {
      setAttachedElements((prev) =>
        prev.filter((se) => !removedSharedIds.has(se.id) || keepSharedIds.has(se.id)),
      )
    }
  }

  const handleRemoveReferenceDesign = (key: string) => {
    const target = referenceDesigns.find((item) => item.key === key)
    if (!target) return
    const hasDeconstruct =
      (target.privateAssets?.length || 0) > 0 ||
      (target.sharedElements?.length || 0) > 0 ||
      (target.sharedPlacements?.length || 0) > 0
    if (hasDeconstruct) {
      if (!window.confirm(`移除「${target.name}」将同时移除其带入的拆解图元，确定继续吗？`)) {
        return
      }
    }
    const remaining = referenceDesigns.filter((item) => item.key !== key)
    setReferenceDesigns(remaining)
    if (hasDeconstruct) {
      removeReferenceDesignCascade(target, remaining)
    }
  }

  const appendReferenceDesignsBatch = (items: AttachedReferenceDesign[]): boolean => {
    if (items.length === 0) return false
    if (!activePage || activePage.page_type === 'flow') {
      toast('交互流程页不支持挂载参考设计稿', 'error')
      return false
    }
    if (activeMasterGoBundle) {
      toast('当前已绑定 MasterGo 快照，请先解除绑定再挂载设计稿', 'error')
      return false
    }
    const current = referenceDesignsRef.current

    // Deduplicate against current list and within batch (aligns with backend M5 422)
    const seenHashes = new Set(current.map((rd) => rd.image_hash.toLowerCase()))
    const seenVersionIds = new Set(current.map((rd) => rd.design_version_id).filter(Boolean) as string[])
    const filtered: AttachedReferenceDesign[] = []
    for (const item of items) {
      const h = item.image_hash.toLowerCase()
      const vid = item.design_version_id || null
      if (seenHashes.has(h) || (vid && seenVersionIds.has(vid))) {
        continue
      }
      seenHashes.add(h)
      if (vid) seenVersionIds.add(vid)
      filtered.push(item)
    }
    if (filtered.length === 0) {
      toast('所选设计稿已在当前对话中，无需重复挂载', 'info')
      return false
    }

    const merged = [...current, ...filtered]
    referenceDesignsRef.current = merged
    setReferenceDesigns(merged)
    return true
  }

  const appendReferenceDesignWithGuard = (next: AttachedReferenceDesign): boolean =>
    appendReferenceDesignsBatch([next])

  const handleUploadTempReference = async (file: File) => {
    if (!activeProjectId || !activePage) return
    if (activePage.page_type === 'flow') {
      toast('交互流程页不支持上传参考设计稿', 'error')
      return
    }
    if (activeMasterGoBundle) {
      toast('当前已绑定 MasterGo 快照，请先解除绑定再上传参考设计稿', 'error')
      return
    }
    const pageToken = pageSession.current()
    const uploadToken = uploadSession.current()
    const canApply = () => pageSession.isCurrent(pageToken) && uploadSession.isCurrent(uploadToken)
    setUploadingTempRefCount((c) => c + 1)
    try {
      const uploaded = await api.uploadTempReference(activeProjectId, file)
      // H5 guard: drop stale response if page switched or MasterGo was bound mid-upload
      if (!canApply() || !canAttachDesignRef.current) {
        return
      }
      const ok = appendReferenceDesignWithGuard({
        key: makeRefKey('temp', uploaded.image_hash),
        source: 'temp',
        image_hash: uploaded.image_hash,
        image_url: uploaded.image_url,
        name: uploaded.name || file.name,
        width: uploaded.width,
        height: uploaded.height,
      })
      if (ok) {
        toast(`已挂载临时设计稿「${uploaded.name || file.name}」`, 'success')
      }
    } catch (err) {
      if (canApply()) {
        toast(err instanceof Error ? err.message : '上传参考设计稿失败', 'error')
      }
    } finally {
      pageSession.runIfCurrent(pageToken, () => setUploadingTempRefCount((c) => Math.max(0, c - 1)))
    }
  }

  const toAttachedLibraryDesign = (picked: PickedLibraryDesign): AttachedReferenceDesign => ({
    key: makeRefKey('library', picked.version.id),
    source: 'library',
    image_hash: picked.version.image_hash,
    image_url: picked.version.image_url,
    name: picked.asset.name,
    width: picked.version.width,
    height: picked.version.height,
    design_asset_id: picked.asset.id,
    design_version_id: picked.version.id,
    design_version_num: picked.version.version_num,
    version_label: picked.version.version_label,
    is_latest: picked.version.is_latest,
    latest_version_num: picked.asset.latest_version_num,
  })

  const handlePickFromLibrary = (picked: PickedLibraryDesign) => {
    const { asset, version } = picked
    if (designLibraryMode === 'deconstruct_pick') {
      if (!canAttachDesign) {
        toast('当前页面不支持拆图元（联调页或已绑定 MasterGo 快照）', 'error')
        return
      }
      setDeconstructInitialRef({
        source_hash: version.image_hash,
        image_url: version.image_url,
        width: version.width,
        height: version.height,
        name: asset.name,
        design_asset_id: asset.id,
        design_version_id: version.id,
        design_version_num: version.version_num,
        version_label: version.version_label,
      })
      setDesignLibraryOpen(false)
      setDeconstructModalOpen(true)
      return
    }
    const ok = appendReferenceDesignWithGuard(toAttachedLibraryDesign(picked))
    if (ok) {
      setDesignLibraryOpen(false)
      toast(`已挂载「${asset.name} · v${version.version_num}」`, 'success')
    }
  }

  const handlePickMultipleFromLibrary = (pickedList: PickedLibraryDesign[]) => {
    if (pickedList.length === 0) return
    const ok = appendReferenceDesignsBatch(pickedList.map(toAttachedLibraryDesign))
    if (ok) {
      toast(
        pickedList.length === 1
          ? `已挂载「${pickedList[0].asset.name} · v${pickedList[0].version.version_num}」`
          : `已按顺序挂载 ${pickedList.length} 张共享设计稿`,
        'success',
      )
    }
  }

  const handleSaveTempToLibrary = async (rd: AttachedReferenceDesign) => {
    try {
      const resp = await fetch(rd.image_url, { credentials: 'include' })
      if (!resp.ok) throw new Error('读取临时参考图失败')
      const blob = await resp.blob()
      const ext = blob.type === 'image/jpeg' ? '.jpg' : blob.type === 'image/webp' ? '.webp' : '.png'
      const safeName = (rd.name || 'design').replace(/\.[a-z0-9]+$/i, '') + ext
      const file = new File([blob], safeName, { type: blob.type || 'image/png' })
      modals.openDesignLibrary('manage', file)
    } catch (err) {
      toast(err instanceof Error ? err.message : '准备存入设计稿库失败', 'error')
    }
  }

  const handleToggleSelectDesign = (designId: string) => {
    const design = projectDesigns.find(item => item.id === designId)
    if (!design) return
    const existing = referenceDesigns.find(item => item.image_hash === design.image_hash && item.source === 'temp')
    if (existing) {
      handleRemoveReferenceDesign(existing.key)
      return
    }
    appendReferenceDesignWithGuard({
      key: makeRefKey('temp', design.image_hash),
      source: 'temp',
      image_hash: design.image_hash,
      image_url: design.image_url,
      name: design.name || '设计稿',
      width: 0,
      height: 0,
    })
  }

  const handleRemovePrivateAsset = (cropHash: string) => {
    setAttachedPrivateAssets((prev) => prev.filter((x) => x.crop_hash !== cropHash))
    setReferenceDesigns((prev) =>
      prev.map((rd) => ({
        ...rd,
        privateAssets: (rd.privateAssets || []).filter((pa) => pa.crop_hash !== cropHash),
      })),
    )
  }

  const handleClearReferenceImage = () => {
    if (referenceDesigns.length === 1) {
      handleRemoveReferenceDesign(referenceDesigns[0].key)
    } else if (referenceDesigns.length > 0) {
      const hasDeconstruct = referenceDesigns.some(
        (rd) => (rd.privateAssets?.length || 0) > 0 || (rd.sharedElements?.length || 0) > 0,
      )
      if (hasDeconstruct && !window.confirm('清空全部参考设计稿将同时移除其拆解图元，确定继续吗？')) {
        return
      }
      if (hasDeconstruct) {
        for (const rd of referenceDesigns) {
          removeReferenceDesignCascade(rd, [])
        }
      }
      setReferenceDesigns([])
    }
  }

  const handleBringToChat: ComponentProps<typeof DesignDeconstructModal>['onBringToChat'] = ({
    privateAssets,
    sharedElements: linked,
    sharedPlacements,
    referenceImageHash,
    referenceImageUrl,
    referenceWidth,
    referenceHeight,
    designAssetId,
    designVersionId,
    designVersionNum,
    designName,
    versionLabel,
  }) => {
    // H3 guard: reject bringing deconstructed assets into MasterGo-bound or flow pages
    if (!canAttachDesignRef.current) {
      toast('当前页面为联调页或已绑定 MasterGo 快照，无法带入拆解图元', 'error')
      return
    }
    const isLibrary = Boolean(designVersionId)
    const current = referenceDesignsRef.current
    const existingIdx = current.findIndex((rd) =>
      isLibrary
        ? rd.design_version_id === designVersionId || rd.image_hash.toLowerCase() === referenceImageHash.toLowerCase()
        : rd.image_hash.toLowerCase() === referenceImageHash.toLowerCase(),
    )
    const newEntry: AttachedReferenceDesign = {
      key: makeRefKey(isLibrary ? 'library' : 'temp', designVersionId || referenceImageHash),
      source: isLibrary ? 'library' : 'temp',
      image_hash: referenceImageHash,
      image_url: referenceImageUrl,
      name: designName || (isLibrary ? '共享设计稿' : '拆解设计稿'),
      width: referenceWidth || 0,
      height: referenceHeight || 0,
      design_asset_id: designAssetId ?? null,
      design_version_id: designVersionId ?? null,
      design_version_num: designVersionNum ?? null,
      version_label: versionLabel ?? null,
      privateAssets,
      sharedElements: linked,
      sharedPlacements,
    }
    const hasExistingDeconstruct = current.some(
      (rd, idx) =>
        idx !== existingIdx &&
        ((rd.privateAssets?.length || 0) > 0 || (rd.sharedPlacements?.length || 0) > 0),
    )
    let nextRefs: AttachedReferenceDesign[]
    let replacedOld: AttachedReferenceDesign[] = []
    if (existingIdx >= 0) {
      replacedOld = [current[existingIdx]]
      nextRefs = current.map((rd, idx) => (idx === existingIdx ? newEntry : rd))
    } else if (hasExistingDeconstruct && (privateAssets.length > 0 || sharedPlacements.length > 0)) {
      // M4 guard: avoid mixing deconstructed crops from multiple designs
      if (!window.confirm('当前已带入另一张设计稿的拆解图元，确定替换为本次拆解的设计稿吗？')) {
        return
      }
      replacedOld = [...current]
      nextRefs = [newEntry]
    } else {
      nextRefs = [...current, newEntry]
    }

    const keepPrivateHashes = new Set<string>()
    const keepSharedIds = new Set<string>()
    for (const rd of nextRefs) {
      for (const pa of rd.privateAssets || []) keepPrivateHashes.add(pa.crop_hash)
      for (const se of rd.sharedElements || []) keepSharedIds.add(se.id)
    }
    const removedPrivate = new Set(
      replacedOld.flatMap((rd) => (rd.privateAssets || []).map((pa) => pa.crop_hash)),
    )
    const removedShared = new Set(
      replacedOld.flatMap((rd) => (rd.sharedElements || []).map((se) => se.id)),
    )
    setAttachedPrivateAssets((prev) => {
      const base = prev.filter((pa) => !removedPrivate.has(pa.crop_hash) || keepPrivateHashes.has(pa.crop_hash))
      const seen = new Set(base.map((pa) => pa.crop_hash))
      return [...base, ...privateAssets.filter((pa) => !seen.has(pa.crop_hash))]
    })
    setAttachedElements((prev) => {
      const base = prev.filter((se) => !removedShared.has(se.id) || keepSharedIds.has(se.id))
      const seen = new Set(base.map((se) => se.id))
      return [...base, ...linked.filter((se) => !seen.has(se.id))]
    })
    setReferenceDesigns(nextRefs)
    if (versions.length === 0 && !promptDraft.trim()) {
      setPromptDraft(loadV0DirectPrompt())
    }
    const countText =
      privateAssets.length > 0 || linked.length > 0
        ? `已带入 ${privateAssets.length} 个私有图元${linked.length ? ` + ${linked.length} 个共享图元` : ''}及设计稿至对话`
        : '已带入设计稿原图至对话'
    toast(
      (activePage?.is_running ?? activeProject?.is_running)
        ? `${countText}（当前有任务运行中，结束后即可发送）`
        : `${countText}，请检查或修改提示词后再点击发送`,
      'success',
    )
  }

  return {
    referenceDesigns, setReferenceDesigns, genMode, setGenMode, uploadingTempRefCount,
    setUploadingTempRefCount, pageSession, canAttachDesign, updateSharedSelection,
    activeMasterGoBundle, setActiveMasterGoBundle, recoverableMasterGoBundle, setRecoverableMasterGoBundle,
    bindMasterGoBundle, handleGenModeChange, handleRemoveReferenceDesign, handleUploadTempReference,
    handlePickFromLibrary, handlePickMultipleFromLibrary, handleSaveTempToLibrary,
    handleToggleSelectDesign, handleRemovePrivateAsset, handleClearReferenceImage, handleBringToChat,
  }
}
