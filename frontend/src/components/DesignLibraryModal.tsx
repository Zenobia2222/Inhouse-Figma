import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Check, Images, Search, Upload, X } from 'lucide-react'
import { api, ApiError } from '../api'
import type {
  DesignAsset,
  DesignAssetDetail,
  DesignAssetVersion,
  DesignLibraryFolder,
  DesignLibraryProject,
} from '../types'
import { DesignDetailDrawer } from './design-library/DesignDetailDrawer'
import { DesignGalleryGrid } from './design-library/DesignGalleryGrid'
import { DesignUploadDialog } from './design-library/DesignUploadDialog'
import { ProjectFolderSidebar } from './design-library/ProjectFolderSidebar'
import type { DuplicatePrompt, PickedLibraryDesign } from './design-library/types'

export type { PickedLibraryDesign } from './design-library/types'

interface Props {
  open: boolean
  mode?: 'manage' | 'pick' | 'deconstruct_pick'
  currentWorkspaceProjectName?: string
  initialUploadFile?: File | null
  /** Maximum number of references allowed to add in this pick session */
  maxSelectCount?: number
  /** Whether current generation mode is full-page V1 / redesign */
  isFullPageBuild?: boolean
  /** Hashes already attached in the composer (to prevent duplicates) */
  existingHashes?: string[]
  /** Whether current page allows entering deconstruct modal (guards MasterGo & flow) */
  canDeconstruct?: boolean
  onClose: () => void
  onPickVersion?: (picked: PickedLibraryDesign) => void
  onPickMultiple?: (pickedList: PickedLibraryDesign[]) => void
  onDeconstructVersion?: (picked: PickedLibraryDesign) => void
  onToast: (msg: string, tone?: 'info' | 'success' | 'error') => void
}

export const DesignLibraryModal: React.FC<Props> = ({
  open,
  mode = 'manage',
  currentWorkspaceProjectName,
  initialUploadFile,
  maxSelectCount = 3,
  isFullPageBuild = false,
  existingHashes = [],
  canDeconstruct = true,
  onClose,
  onPickVersion,
  onPickMultiple,
  onDeconstructVersion,
  onToast,
}) => {
  const [projects, setProjects] = useState<DesignLibraryProject[]>([])
  const [selectedProjectId, setSelectedProjectId] = useState<string | null>(null)
  const [folders, setFolders] = useState<DesignLibraryFolder[]>([])
  const [foldersError, setFoldersError] = useState<string | null>(null)
  const [folderFilter, setFolderFilter] = useState<'all' | 'uncategorized' | string>('all')
  const [scope, setScope] = useState<'all' | 'mine' | 'week'>('all')
  const [query, setQuery] = useState('')
  const [assets, setAssets] = useState<DesignAsset[]>([])
  const [loadingList, setLoadingList] = useState(false)

  const [activeAssetId, setActiveAssetId] = useState<string | null>(null)
  const [detail, setDetail] = useState<DesignAssetDetail | null>(null)
  const [loadingDetail, setLoadingDetail] = useState(false)
  const [selectedVersionId, setSelectedVersionId] = useState<string | null>(null)

  const [compareMode, setCompareMode] = useState(false)
  const [compareLeftId, setCompareLeftId] = useState<string | null>(null)
  const [compareRightId, setCompareRightId] = useState<string | null>(null)
  const [zoomImage, setZoomImage] = useState<{ url: string; title: string } | null>(null)

  // Ordered draft selection in pick mode
  const [stagedPicks, setStagedPicks] = useState<PickedLibraryDesign[]>([])

  const [uploadOpen, setUploadOpen] = useState<'none' | 'create' | 'append'>('none')
  const [uploadFile, setUploadFile] = useState<File | null>(null)
  const [uploadName, setUploadName] = useState('')
  const [uploadLabel, setUploadLabel] = useState('')
  const [uploadNote, setUploadNote] = useState('')
  const [uploadMasterGoUrl, setUploadMasterGoUrl] = useState('')
  const [uploading, setUploading] = useState(false)
  const [duplicateInfo, setDuplicateInfo] = useState<DuplicatePrompt | null>(null)

  const [confirmDeleteFolder, setConfirmDeleteFolder] = useState<{
    folder: DesignLibraryFolder
    count: number
  } | null>(null)

  // Request sequence guards (H6)
  const projectsReqIdRef = useRef(0)
  const foldersReqIdRef = useRef(0)
  const assetsReqIdRef = useRef(0)
  const detailReqIdRef = useRef(0)

  const existingHashSet = useMemo(
    () => new Set(existingHashes.map((h) => h.trim().toLowerCase()).filter(Boolean)),
    [existingHashes],
  )

  const loadProjects = useCallback(
    async (keepProjectId?: string | null) => {
      const reqId = ++projectsReqIdRef.current
      try {
        const list = await api.listDesignLibraryProjects()
        if (reqId !== projectsReqIdRef.current) return
        setProjects(list)
        setSelectedProjectId((prev) => {
          const target = keepProjectId !== undefined ? keepProjectId : prev
          if (target && list.some((p) => p.id === target)) return target
          return list[0]?.id ?? null
        })
      } catch (err) {
        if (reqId !== projectsReqIdRef.current) return
        onToast(err instanceof Error ? err.message : '加载设计稿库项目失败', 'error')
      }
    },
    [onToast],
  )

  const loadFolders = useCallback(async (pid: string | null) => {
    const reqId = ++foldersReqIdRef.current
    if (!pid) {
      setFolders([])
      setFoldersError(null)
      return
    }
    setFoldersError(null)
    try {
      const list = await api.listDesignLibraryFolders(pid)
      if (reqId !== foldersReqIdRef.current) return
      setFolders(list)
    } catch (err) {
      if (reqId !== foldersReqIdRef.current) return
      setFolders([])
      setFoldersError(err instanceof Error ? err.message : '加载文件夹失败')
    }
  }, [])

  const loadAssets = useCallback(async () => {
    const reqId = ++assetsReqIdRef.current
    setLoadingList(true)
    try {
      const params: {
        project_id?: string
        folder_id?: string
        uncategorized?: boolean
        q?: string
        scope?: 'all' | 'mine' | 'week'
      } = { scope }
      const trimmedQ = query.trim()
      if (trimmedQ) {
        params.q = trimmedQ
      }
      if (selectedProjectId && !trimmedQ) {
        params.project_id = selectedProjectId
        if (folderFilter === 'uncategorized') params.uncategorized = true
        else if (folderFilter !== 'all') params.folder_id = folderFilter
      }
      const list = await api.listDesignAssets(params)
      if (reqId !== assetsReqIdRef.current) return
      setAssets(list)
    } catch (err) {
      if (reqId !== assetsReqIdRef.current) return
      onToast(err instanceof Error ? err.message : '加载设计稿列表失败', 'error')
    } finally {
      if (reqId === assetsReqIdRef.current) setLoadingList(false)
    }
  }, [selectedProjectId, folderFilter, scope, query, onToast])

  const loadDetail = useCallback(
    async (assetId: string | null, preferredVersionId?: string | null) => {
      const reqId = ++detailReqIdRef.current
      if (!assetId) {
        setDetail(null)
        setSelectedVersionId(null)
        setLoadingDetail(false)
        return
      }
      setLoadingDetail(true)
      try {
        const d = await api.getDesignAssetDetail(assetId)
        if (reqId !== detailReqIdRef.current) return
        setDetail(d)
        const targetVer =
          (preferredVersionId && d.versions.find((v) => v.id === preferredVersionId)) ||
          d.versions.find((v) => v.is_latest) ||
          d.versions[0] ||
          null
        setSelectedVersionId(targetVer?.id ?? null)
        if (d.versions.length >= 2) {
          setCompareRightId(d.versions[0].id)
          setCompareLeftId(d.versions[1].id)
        } else {
          setCompareMode(false)
        }
      } catch (err) {
        if (reqId !== detailReqIdRef.current) return
        onToast(err instanceof Error ? err.message : '加载设计稿详情失败', 'error')
        setDetail(null)
      } finally {
        if (reqId === detailReqIdRef.current) setLoadingDetail(false)
      }
    },
    [onToast],
  )

  useEffect(() => {
    if (!open) return
    setCompareMode(false)
    setZoomImage(null)
    setDuplicateInfo(null)
    setUploadOpen('none')
    setStagedPicks([])
    setActiveAssetId(null)
    setDetail(null)
    void loadProjects()
    if (initialUploadFile) {
      setUploadFile(initialUploadFile)
      setUploadName(initialUploadFile.name.replace(/\.[^.]+$/, '').slice(0, 80))
      setUploadLabel('')
      setUploadNote('')
      setUploadMasterGoUrl('')
      setUploadOpen('create')
    }
  }, [open, initialUploadFile, loadProjects])

  useEffect(() => {
    if (!open) return
    void loadFolders(selectedProjectId)
  }, [open, selectedProjectId, loadFolders])

  useEffect(() => {
    if (!open) return
    const t = window.setTimeout(() => void loadAssets(), 120)
    return () => window.clearTimeout(t)
  }, [open, loadAssets])

  useEffect(() => {
    if (!open) return
    void loadDetail(activeAssetId)
  }, [open, activeAssetId, loadDetail])

  const selectedVersion = useMemo(
    () => detail?.versions.find((v) => v.id === selectedVersionId) || detail?.versions[0] || null,
    [detail, selectedVersionId],
  )

  const alignedDetail = detail && activeAssetId && detail.id === activeAssetId ? detail : null

  if (!open) return null

  const handleSelectProject = (projectId: string) => {
    if (projectId === selectedProjectId) return
    setSelectedProjectId(projectId)
    setFolderFilter('all')
    setActiveAssetId(null)
    setDetail(null)
    setCompareMode(false)
  }

  const handleCreateProject = async () => {
    const raw = window.prompt('新建设计稿库项目名称：', currentWorkspaceProjectName || '')
    const name = raw?.trim()
    if (!name) return
    try {
      const created = await api.createDesignLibraryProject({ name })
      await loadProjects(created.id)
      setFolderFilter('all')
      setActiveAssetId(null)
      setDetail(null)
      onToast(`已创建项目「${created.name}」`, 'success')
    } catch (err) {
      onToast(err instanceof Error ? err.message : '创建项目失败', 'error')
    }
  }

  const handleRenameProject = async (proj: DesignLibraryProject) => {
    const next = window.prompt('重命名项目：', proj.name)?.trim()
    if (!next || next === proj.name) return
    try {
      await api.updateDesignLibraryProject(proj.id, { name: next })
      await loadProjects(proj.id)
      onToast('已重命名项目', 'success')
    } catch (err) {
      onToast(err instanceof Error ? err.message : '重命名失败', 'error')
    }
  }

  const handleDeleteProject = async (proj: DesignLibraryProject) => {
    if (!window.confirm(`确认删除项目「${proj.name}」？历史版本与已引用记录不会丢失。`)) return
    try {
      await api.deleteDesignLibraryProject(proj.id)
      setActiveAssetId(null)
      setDetail(null)
      await loadProjects(null)
      onToast('已删除项目', 'info')
    } catch (err) {
      onToast(err instanceof Error ? err.message : '删除项目失败', 'error')
    }
  }

  const handleCreateFolder = async () => {
    if (!selectedProjectId) return
    const name = window.prompt('新建文件夹名称：')?.trim()
    if (!name) return
    try {
      const created = await api.createDesignLibraryFolder(selectedProjectId, { name })
      await loadFolders(selectedProjectId)
      setFolderFilter(created.id)
      onToast(`已创建文件夹「${created.name}」`, 'success')
    } catch (err) {
      onToast(err instanceof Error ? err.message : '创建文件夹失败', 'error')
    }
  }

  const handleRenameFolder = async (folder: DesignLibraryFolder) => {
    const next = window.prompt('重命名文件夹：', folder.name)?.trim()
    if (!next || next === folder.name) return
    try {
      await api.updateDesignLibraryFolder(folder.id, { name: next })
      await loadFolders(selectedProjectId)
      onToast('已重命名文件夹', 'success')
    } catch (err) {
      onToast(err instanceof Error ? err.message : '重命名失败', 'error')
    }
  }

  const handleDeleteFolder = async (folder: DesignLibraryFolder, forceMove = false) => {
    try {
      await api.deleteDesignLibraryFolder(folder.id, forceMove)
      setConfirmDeleteFolder(null)
      if (folderFilter === folder.id) setFolderFilter('all')
      await Promise.all([loadFolders(selectedProjectId), loadAssets()])
      onToast(forceMove ? '已删除文件夹并将稿件移入「未分类」' : '已删除文件夹', 'info')
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        const d = err.detail as { asset_count?: number } | undefined
        setConfirmDeleteFolder({ folder, count: d?.asset_count ?? folder.asset_count })
        return
      }
      onToast(err instanceof Error ? err.message : '删除文件夹失败', 'error')
    }
  }

  const openCreateUpload = (file: File | null = null) => {
    if (!selectedProjectId) {
      onToast('请先在左侧新建或选择一个共享项目', 'error')
      return
    }
    setDuplicateInfo(null)
    setUploadFile(file)
    setUploadName(file ? file.name.replace(/\.[^.]+$/, '').slice(0, 80) : '')
    setUploadLabel('')
    setUploadNote('')
    setUploadMasterGoUrl('')
    setUploadOpen('create')
  }

  const submitUpload = async (action: 'create' | 'append', force = false) => {
    if (!uploadFile) {
      onToast('请先选择图片文件（PNG / JPG / WebP）', 'error')
      return
    }
    setUploading(true)
    setDuplicateInfo(null)
    try {
      const fd = new FormData()
      fd.append('file', uploadFile)
      fd.append('version_label', uploadLabel)
      fd.append('note', uploadNote.trim().slice(0, 80))
      if (uploadMasterGoUrl.trim()) fd.append('mastergo_url', uploadMasterGoUrl.trim())
      if (force) fd.append('force', 'true')

      if (action === 'create') {
        if (!selectedProjectId) {
          onToast('请先新建或选择一个设计稿库项目', 'error')
          return
        }
        const name = uploadName.trim() || uploadFile.name.replace(/\.[^.]+$/, '')
        fd.append('library_project_id', selectedProjectId)
        fd.append('name', name.slice(0, 120))
        if (folderFilter !== 'all' && folderFilter !== 'uncategorized') {
          fd.append('folder_id', folderFilter)
        }
        const created = await api.createDesignAsset(fd)
        onToast(`已上传「${created.name}」v1`, 'success')
        setUploadOpen('none')
        setUploadFile(null)
        await Promise.all([loadProjects(selectedProjectId), loadFolders(selectedProjectId), loadAssets()])
        setActiveAssetId(created.id)
      } else {
        if (!alignedDetail) return
        const ver = await api.appendDesignAssetVersion(alignedDetail.id, fd)
        onToast(`已更新「${alignedDetail.name}」至 v${ver.version_num}`, 'success')
        setUploadOpen('none')
        setUploadFile(null)
        await Promise.all([loadAssets(), loadDetail(alignedDetail.id, ver.id)])
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        const d = err.detail as {
          code?: string
          message?: string
          existing_asset_id?: string
          existing_project_id?: string
          existing_version_id?: string
          existing_version_num?: number
        } | undefined
        if (d?.code === 'DESIGN_DUPLICATE' && d.existing_asset_id) {
          setDuplicateInfo({
            message: d.message || err.message,
            existing_asset_id: d.existing_asset_id,
            existing_project_id: d.existing_project_id || '',
            existing_version_id: d.existing_version_id || '',
            existing_version_num: d.existing_version_num || 1,
            retryAction: action,
          })
          return
        }
      }
      onToast(err instanceof Error ? err.message : '上传失败', 'error')
    } finally {
      setUploading(false)
    }
  }

  const handleRenameAsset = async () => {
    if (!alignedDetail) return
    const next = window.prompt('重命名设计稿：', alignedDetail.name)?.trim()
    if (!next || next === alignedDetail.name) return
    try {
      await api.updateDesignAsset(alignedDetail.id, { name: next })
      await Promise.all([loadAssets(), loadDetail(alignedDetail.id, selectedVersionId)])
      onToast('已重命名设计稿', 'success')
    } catch (err) {
      onToast(err instanceof Error ? err.message : '重命名失败', 'error')
    }
  }

  const handleMoveAsset = async (nextFolderId: string) => {
    if (!alignedDetail) return
    try {
      await api.updateDesignAsset(alignedDetail.id, {
        folder_id: nextFolderId === 'uncategorized' ? null : nextFolderId,
      })
      await Promise.all([
        loadFolders(selectedProjectId),
        loadAssets(),
        loadDetail(alignedDetail.id, selectedVersionId),
      ])
      onToast('已移动设计稿', 'success')
    } catch (err) {
      onToast(err instanceof Error ? err.message : '移动失败', 'error')
    }
  }

  const handleDeleteAsset = async () => {
    if (!alignedDetail) return
    if (!window.confirm(`确认删除「${alignedDetail.name}」？历史 Run 引用仍永久有效。`)) return
    try {
      await api.deleteDesignAsset(alignedDetail.id)
      setStagedPicks((prev) => prev.filter((item) => item.asset.id !== alignedDetail.id))
      setActiveAssetId(null)
      setDetail(null)
      await Promise.all([loadProjects(selectedProjectId), loadFolders(selectedProjectId), loadAssets()])
      onToast('已删除设计稿', 'info')
    } catch (err) {
      onToast(err instanceof Error ? err.message : '删除失败', 'error')
    }
  }

  const handleDeleteVersion = async (v: DesignAssetVersion) => {
    if (!alignedDetail) return
    if (!window.confirm(`确认删除「${alignedDetail.name}」的 v${v.version_num}？已引用该版本的历史记录不受影响。`)) {
      return
    }
    try {
      await api.deleteDesignAssetVersion(v.id)
      setStagedPicks((prev) => prev.filter((item) => item.version.id !== v.id))
      await Promise.all([loadAssets(), loadDetail(alignedDetail.id)])
      onToast(`已删除版本 v${v.version_num}`, 'info')
    } catch (err) {
      onToast(err instanceof Error ? err.message : '删除版本失败', 'error')
    }
  }

  // Ordered multi-pick toggle from gallery card (uses latest_version directly, zero extra RTT)
  const handleToggleStageAsset = (asset: DesignAsset) => {
    const existingIdx = stagedPicks.findIndex((p) => p.asset.id === asset.id)
    if (existingIdx >= 0) {
      setStagedPicks((prev) => prev.filter((_, idx) => idx !== existingIdx))
      return
    }
    const latest = asset.latest_version
    if (!latest) {
      onToast('该设计稿暂无可用版本', 'error')
      return
    }
    const lowerHash = latest.image_hash.toLowerCase()
    if (existingHashSet.has(lowerHash)) {
      onToast(`「${asset.name}」已在当前对话中，无需重复挂载`, 'info')
      return
    }
    if (maxSelectCount <= 0) {
      onToast('当前对话参考图已达上限，请先移除已有参考图', 'error')
      return
    }
    if (stagedPicks.length >= maxSelectCount && maxSelectCount > 1) {
      onToast(`当前最多还可选择 ${maxSelectCount} 张设计稿`, 'info')
      return
    }
    setStagedPicks((prev) => {
      if (prev.some((p) => p.asset.id === asset.id || p.version.image_hash.toLowerCase() === lowerHash)) {
        onToast('已选择相同图片的设计稿', 'info')
        return prev
      }
      if (maxSelectCount === 1) {
        return [{ asset, version: latest }]
      }
      if (prev.length >= maxSelectCount) return prev
      return [...prev, { asset, version: latest }]
    })
  }

  // Pick specific version from detail drawer
  const handlePickFromDrawer = (d: DesignAssetDetail, v: DesignAssetVersion) => {
    if (mode === 'deconstruct_pick' || mode === 'manage') {
      onPickVersion?.({ asset: d, version: v })
      return
    }
    // In pick mode, stage or update the chosen version in ordered draft
    const lowerHash = v.image_hash.toLowerCase()
    if (existingHashSet.has(lowerHash)) {
      onToast(`「${d.name} · v${v.version_num}」已在当前对话中`, 'info')
      return
    }
    setStagedPicks((prev) => {
      const idx = prev.findIndex((p) => p.asset.id === d.id)
      if (idx >= 0) {
        return prev.map((p, i) => (i === idx ? { asset: d, version: v } : p))
      }
      if (prev.some((p) => p.version.image_hash.toLowerCase() === lowerHash)) {
        onToast('已选择相同图片的设计稿', 'info')
        return prev
      }
      if (maxSelectCount === 1) {
        return [{ asset: d, version: v }]
      }
      if (prev.length >= maxSelectCount) {
        onToast(`当前最多还可选择 ${maxSelectCount} 张设计稿`, 'info')
        return prev
      }
      return [...prev, { asset: d, version: v }]
    })
  }

  const handleConfirmStagedPicks = () => {
    if (stagedPicks.length === 0) return
    if (onPickMultiple) {
      onPickMultiple(stagedPicks)
    } else if (onPickVersion) {
      onPickVersion(stagedPicks[0])
    }
    onClose()
  }

  const drawerOpen = Boolean(activeAssetId)

  return (
    <div className="fixed inset-0 z-50 bg-black/65 backdrop-blur-sm flex items-center justify-center p-3 lg:p-5">
      <div
        className="w-[95vw] max-w-[1400px] h-[88vh] rounded-2xl border flex flex-col overflow-hidden shadow-2xl"
        style={{
          backgroundColor: 'var(--pf-bg-panel)',
          borderColor: 'var(--pf-border-strong)',
          color: 'var(--pf-text)',
        }}
      >
        {/* Header */}
        <div
          className="px-4 py-3 border-b flex items-center justify-between gap-3 shrink-0"
          style={{ borderColor: 'var(--pf-border)', backgroundColor: 'var(--pf-bg-subtle)' }}
        >
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="w-8 h-8 rounded-lg flex items-center justify-center pf-btn-accent-soft shrink-0">
              <Images className="w-4 h-4" />
            </div>
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <h2 className="text-sm font-semibold truncate">
                  {mode === 'pick'
                    ? '从团队设计稿库选择参考图'
                    : mode === 'deconstruct_pick'
                      ? '选择要拆解图元的设计稿'
                      : '团队共享设计稿库'}
                </h2>
                {mode === 'pick' && (
                  <span className="pf-btn-accent-soft px-2 py-0.5 rounded-full text-[10px] font-medium shrink-0">
                    {isFullPageBuild
                      ? '首版整页还原 · 限选 1 张'
                      : `增量分支融入 · 还可再选 ${Math.max(0, maxSelectCount - stagedPicks.length)} 张`}
                  </span>
                )}
              </div>
              <p className="text-[11px] truncate" style={{ color: 'var(--pf-text-muted)' }}>
                {mode === 'pick'
                  ? '直接点击卡片快速勾选（默认最新版），或点「历史版本」切换指定版本后统一带入对话'
                  : '团队共享 · 支持直接拖入 PNG 上传 · 版本自动递增（v1 / v2 / v3）且历史引用永不断链'}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            <div className="relative">
              <Search
                className="w-3.5 h-3.5 absolute left-2.5 top-1/2 -translate-y-1/2"
                style={{ color: 'var(--pf-text-muted)' }}
              />
              <input
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="搜名称 / 标签 / 说明 / 上传人"
                className="pf-input pl-8 pr-2.5 py-1 text-xs w-56"
              />
            </div>
            <select
              value={scope}
              onChange={(e) => setScope(e.target.value as 'all' | 'mine' | 'week')}
              className="pf-input px-2 py-1 text-xs cursor-pointer"
            >
              <option value="all">全部</option>
              <option value="mine">仅我上传</option>
              <option value="week">本周更新</option>
            </select>
            <button
              type="button"
              disabled={!selectedProjectId}
              onClick={() => openCreateUpload(null)}
              className="pf-btn-primary px-3 py-1.5 text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-40"
            >
              <Upload className="w-3.5 h-3.5" />
              上传设计稿
            </button>
            <button type="button" onClick={onClose} className="pf-btn-ghost p-1.5 cursor-pointer">
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        {/* Main body: 2-column gallery by default, drawer slides in on demand */}
        <div className="flex-1 min-h-0 flex">
          <div className="w-[228px] shrink-0 flex flex-col min-h-0">
            <ProjectFolderSidebar
              projects={projects}
              selectedProjectId={selectedProjectId}
              folders={folders}
              foldersError={foldersError}
              folderFilter={folderFilter}
              onSelectProject={handleSelectProject}
              onSelectFolderFilter={(f) => setFolderFilter(f)}
              onCreateProject={handleCreateProject}
              onRenameProject={handleRenameProject}
              onDeleteProject={handleDeleteProject}
              onCreateFolder={handleCreateFolder}
              onRenameFolder={handleRenameFolder}
              onDeleteFolder={(f) => void handleDeleteFolder(f, false)}
              onRetryFolders={() => void loadFolders(selectedProjectId)}
            />
          </div>

          <DesignGalleryGrid
            mode={mode}
            assets={assets}
            loading={loadingList}
            query={query}
            hasSelectedProject={Boolean(selectedProjectId)}
            activeAssetId={activeAssetId}
            drawerOpen={drawerOpen}
            stagedAssetIds={stagedPicks.map((p) => p.asset.id)}
            existingHashes={existingHashSet}
            maxSelectable={maxSelectCount}
            onInspectAsset={(asset) => setActiveAssetId(asset.id)}
            onToggleStageAsset={(asset) => handleToggleStageAsset(asset)}
            onDropUploadFile={(file) => openCreateUpload(file)}
            onTriggerUpload={() => openCreateUpload(null)}
          />

          {drawerOpen && (
            <DesignDetailDrawer
              mode={mode}
              activeAssetId={activeAssetId}
              detail={alignedDetail}
              loading={loadingDetail}
              folders={folders}
              selectedVersion={selectedVersion}
              selectedVersionId={selectedVersionId}
              compareMode={compareMode}
              compareLeftId={compareLeftId}
              compareRightId={compareRightId}
              canDeconstruct={canDeconstruct}
              onCloseDrawer={() => {
                setActiveAssetId(null)
                setDetail(null)
                setCompareMode(false)
              }}
              onSelectVersionId={setSelectedVersionId}
              onToggleCompareMode={() => setCompareMode((v) => !v)}
              onChangeCompareLeft={setCompareLeftId}
              onChangeCompareRight={setCompareRightId}
              onZoomImage={setZoomImage}
              onRenameAsset={() => void handleRenameAsset()}
              onMoveAsset={(fid) => void handleMoveAsset(fid)}
              onDeleteAsset={() => void handleDeleteAsset()}
              onOpenAppendVersion={() => {
                setDuplicateInfo(null)
                setUploadFile(null)
                setUploadLabel('')
                setUploadNote('')
                setUploadMasterGoUrl('')
                setUploadOpen('append')
              }}
              onDeleteVersion={(v) => void handleDeleteVersion(v)}
              onPickThisVersion={handlePickFromDrawer}
              onDeconstructThisVersion={
                onDeconstructVersion
                  ? (d, v) => onDeconstructVersion({ asset: d, version: v })
                  : undefined
              }
            />
          )}
        </div>

        {/* Bottom Selection Bar (pick mode) */}
        {mode === 'pick' && (
          <div
            className="px-4 py-2.5 border-t flex items-center justify-between gap-3 shrink-0"
            style={{ borderColor: 'var(--pf-border)', backgroundColor: 'var(--pf-bg-subtle)' }}
          >
            <div className="flex items-center gap-2 min-w-0 overflow-x-auto">
              {stagedPicks.length === 0 ? (
                <span className="text-xs" style={{ color: 'var(--pf-text-muted)' }}>
                  点击上方设计稿卡片进行勾选（最多 {maxSelectCount} 张）
                </span>
              ) : (
                stagedPicks.map((item, idx) => (
                  <div
                    key={item.version.id}
                    className="flex items-center gap-1.5 pl-1 pr-2 py-1 rounded-lg border text-xs shrink-0"
                    style={{ backgroundColor: 'var(--pf-bg-card)', borderColor: 'var(--pf-border)' }}
                  >
                    <span
                      className="px-1.5 py-0.5 rounded text-[10px] font-mono text-white"
                      style={{ backgroundColor: 'var(--pf-accent)' }}
                    >
                      #{idx + 1}
                    </span>
                    <img
                      src={item.version.thumb_url || item.version.image_url}
                      alt={item.asset.name}
                      className="w-6 h-6 rounded object-cover bg-black/20"
                    />
                    <span className="max-w-[120px] truncate font-medium">
                      {item.asset.name} · v{item.version.version_num}
                    </span>
                    <button
                      type="button"
                      onClick={() => setStagedPicks((prev) => prev.filter((_, i) => i !== idx))}
                      className="p-0.5 rounded hover:bg-black/10 cursor-pointer"
                    >
                      <X className="w-3 h-3" />
                    </button>
                  </div>
                ))
              )}
            </div>
            <div className="flex items-center gap-2 shrink-0">
              {stagedPicks.length > 0 && (
                <button
                  type="button"
                  onClick={() => setStagedPicks([])}
                  className="pf-btn-ghost px-2.5 py-1.5 text-xs cursor-pointer"
                >
                  清空已选
                </button>
              )}
              <button
                type="button"
                disabled={stagedPicks.length === 0}
                onClick={handleConfirmStagedPicks}
                className="pf-btn-primary px-4 py-1.5 text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-40"
              >
                <Check className="w-3.5 h-3.5" />
                确认带入对话 ({stagedPicks.length})
              </button>
            </div>
          </div>
        )}
      </div>

      {/* Upload / Append version modal */}
      {uploadOpen !== 'none' && (
        <DesignUploadDialog
          mode={uploadOpen}
          assetNameForAppend={alignedDetail?.name}
          nextVersionNum={(alignedDetail?.latest_version_num ?? 0) + 1}
          uploadFile={uploadFile}
          uploadName={uploadName}
          uploadLabel={uploadLabel}
          uploadNote={uploadNote}
          uploadMasterGoUrl={uploadMasterGoUrl}
          uploading={uploading}
          duplicateInfo={duplicateInfo}
          onChangeFile={setUploadFile}
          onChangeName={setUploadName}
          onChangeLabel={setUploadLabel}
          onChangeNote={setUploadNote}
          onChangeMasterGoUrl={setUploadMasterGoUrl}
          onCancel={() => {
            setUploadOpen('none')
            setDuplicateInfo(null)
          }}
          onSubmit={(force) => void submitUpload(uploadOpen, Boolean(force))}
          onJumpExistingDuplicate={(dup) => {
            setUploadOpen('none')
            setDuplicateInfo(null)
            if (dup.existing_project_id) setSelectedProjectId(dup.existing_project_id)
            setFolderFilter('all')
            setActiveAssetId(dup.existing_asset_id)
          }}
        />
      )}

      {/* Non-empty folder delete confirm */}
      {confirmDeleteFolder && (
        <div className="fixed inset-0 z-[65] bg-black/60 flex items-center justify-center p-4">
          <div
            className="w-full max-w-sm rounded-2xl border p-5 space-y-4 shadow-2xl"
            style={{
              backgroundColor: 'var(--pf-bg-panel)',
              borderColor: 'var(--pf-border-strong)',
              color: 'var(--pf-text)',
            }}
          >
            <h3 className="text-sm font-semibold">删除非空文件夹</h3>
            <p className="text-xs leading-relaxed" style={{ color: 'var(--pf-text-secondary)' }}>
              文件夹「{confirmDeleteFolder.folder.name}」内还有 {confirmDeleteFolder.count}{' '}
              张设计稿。继续删除会将这些设计稿自动移至「未分类」，历史版本不受影响。
            </p>
            <div className="flex items-center justify-end gap-2">
              <button
                type="button"
                onClick={() => setConfirmDeleteFolder(null)}
                className="pf-btn px-3 py-1.5 text-xs cursor-pointer"
              >
                取消
              </button>
              <button
                type="button"
                onClick={() => void handleDeleteFolder(confirmDeleteFolder.folder, true)}
                className="pf-pill-danger px-3 py-1.5 rounded-lg text-xs font-medium cursor-pointer"
              >
                确认删除并移至未分类
              </button>
            </div>
          </div>
        </div>
      )}

      {/* 1:1 Image Zoom Lightbox */}
      {zoomImage && (
        <div
          onClick={() => setZoomImage(null)}
          className="fixed inset-0 z-[70] bg-black/85 backdrop-blur-xs flex flex-col items-center justify-center p-6 cursor-zoom-out"
        >
          <div className="mb-3 flex items-center gap-3 text-white text-xs">
            <span className="font-medium">{zoomImage.title}</span>
            <span className="opacity-65">点击任意处关闭</span>
          </div>
          <img
            src={zoomImage.url}
            alt={zoomImage.title}
            className="max-w-[92vw] max-h-[82vh] object-contain rounded-lg shadow-2xl"
          />
        </div>
      )}
    </div>
  )
}
