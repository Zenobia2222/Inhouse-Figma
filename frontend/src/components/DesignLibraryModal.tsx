import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  ArrowLeftRight,
  Check,
  ChevronRight,
  Folder,
  FolderPlus,
  Images,
  Loader2,
  Pencil,
  Plus,
  Scissors,
  Search,
  Trash2,
  Upload,
  X,
  ZoomIn,
} from 'lucide-react'
import { api, ApiError } from '../api'
import type {
  DesignAsset,
  DesignAssetDetail,
  DesignAssetVersion,
  DesignLibraryFolder,
  DesignLibraryProject,
} from '../types'

export interface PickedLibraryDesign {
  asset: DesignAsset
  version: DesignAssetVersion
}

interface DuplicatePrompt {
  message: string
  existing_asset_id: string
  existing_project_id: string
  existing_version_id: string
  existing_version_num: number
  retryAction: 'create' | 'append'
}

interface Props {
  open: boolean
  mode?: 'manage' | 'pick' | 'deconstruct_pick'
  currentWorkspaceProjectName?: string
  initialUploadFile?: File | null
  onClose: () => void
  onPickVersion?: (picked: PickedLibraryDesign) => void
  onDeconstructVersion?: (picked: PickedLibraryDesign) => void
  onToast: (msg: string, tone?: 'info' | 'success' | 'error') => void
}

const VERSION_LABELS = ['', '评审中', '已定稿', '临时草稿'] as const

function formatSize(bytes: number): string {
  if (!bytes || bytes <= 0) return '—'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
}

function formatDate(iso: string): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

export const DesignLibraryModal: React.FC<Props> = ({
  open,
  mode = 'manage',
  currentWorkspaceProjectName,
  initialUploadFile,
  onClose,
  onPickVersion,
  onDeconstructVersion,
  onToast,
}) => {
  const [projects, setProjects] = useState<DesignLibraryProject[]>([])
  const [selectedProjectId, setSelectedProjectId] = useState<string | null>(null)
  const [folders, setFolders] = useState<DesignLibraryFolder[]>([])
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

  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const versionInputRef = useRef<HTMLInputElement | null>(null)

  const loadProjects = useCallback(async (keepProjectId?: string | null) => {
    try {
      const list = await api.listDesignLibraryProjects()
      setProjects(list)
      setSelectedProjectId((prev) => {
        const target = keepProjectId !== undefined ? keepProjectId : prev
        if (target && list.some((p) => p.id === target)) return target
        return list[0]?.id ?? null
      })
    } catch (err) {
      onToast(err instanceof Error ? err.message : '加载设计稿库项目失败', 'error')
    }
  }, [onToast])

  const loadFolders = useCallback(async (pid: string | null) => {
    if (!pid) {
      setFolders([])
      return
    }
    try {
      const list = await api.listDesignLibraryFolders(pid)
      setFolders(list)
    } catch {
      setFolders([])
    }
  }, [])

  const loadAssets = useCallback(async () => {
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
      setAssets(list)
    } catch (err) {
      onToast(err instanceof Error ? err.message : '加载设计稿列表失败', 'error')
    } finally {
      setLoadingList(false)
    }
  }, [selectedProjectId, folderFilter, scope, query, onToast])

  const loadDetail = useCallback(async (assetId: string | null, preferredVersionId?: string | null) => {
    if (!assetId) {
      setDetail(null)
      setSelectedVersionId(null)
      return
    }
    setLoadingDetail(true)
    try {
      const d = await api.getDesignAssetDetail(assetId)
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
      onToast(err instanceof Error ? err.message : '加载设计稿详情失败', 'error')
      setDetail(null)
    } finally {
      setLoadingDetail(false)
    }
  }, [onToast])

  useEffect(() => {
    if (!open) return
    setCompareMode(false)
    setZoomImage(null)
    setDuplicateInfo(null)
    setUploadOpen('none')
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
  const compareLeft = useMemo(
    () => detail?.versions.find((v) => v.id === compareLeftId) || null,
    [detail, compareLeftId],
  )
  const compareRight = useMemo(
    () => detail?.versions.find((v) => v.id === compareRightId) || null,
    [detail, compareRightId],
  )

  if (!open) return null

  const handleCreateProject = async () => {
    const raw = window.prompt(
      '新建设计稿库项目名称：',
      currentWorkspaceProjectName || '',
    )
    const name = raw?.trim()
    if (!name) return
    try {
      const created = await api.createDesignLibraryProject({ name })
      await loadProjects(created.id)
      setFolderFilter('all')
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
      onToast(
        forceMove ? `已删除文件夹并将稿件移入「未分类」` : '已删除文件夹',
        'info',
      )
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        const d = err.detail as { asset_count?: number } | undefined
        setConfirmDeleteFolder({ folder, count: d?.asset_count ?? folder.asset_count })
        return
      }
      onToast(err instanceof Error ? err.message : '删除文件夹失败', 'error')
    }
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
        if (!detail) return
        const ver = await api.appendDesignAssetVersion(detail.id, fd)
        onToast(`已更新「${detail.name}」至 v${ver.version_num}`, 'success')
        setUploadOpen('none')
        setUploadFile(null)
        await Promise.all([loadAssets(), loadDetail(detail.id, ver.id)])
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
    if (!detail) return
    const next = window.prompt('重命名设计稿：', detail.name)?.trim()
    if (!next || next === detail.name) return
    try {
      await api.updateDesignAsset(detail.id, { name: next })
      await Promise.all([loadAssets(), loadDetail(detail.id, selectedVersionId)])
      onToast('已重命名设计稿', 'success')
    } catch (err) {
      onToast(err instanceof Error ? err.message : '重命名失败', 'error')
    }
  }

  const handleMoveAsset = async (nextFolderId: string) => {
    if (!detail) return
    try {
      await api.updateDesignAsset(detail.id, {
        folder_id: nextFolderId === 'uncategorized' ? null : nextFolderId,
      })
      await Promise.all([loadFolders(selectedProjectId), loadAssets(), loadDetail(detail.id, selectedVersionId)])
      onToast('已移动设计稿', 'success')
    } catch (err) {
      onToast(err instanceof Error ? err.message : '移动失败', 'error')
    }
  }

  const handleDeleteAsset = async () => {
    if (!detail) return
    if (!window.confirm(`确认删除「${detail.name}」？历史 Run 引用仍永久有效。`)) return
    try {
      await api.deleteDesignAsset(detail.id)
      setActiveAssetId(null)
      setDetail(null)
      await Promise.all([loadProjects(selectedProjectId), loadFolders(selectedProjectId), loadAssets()])
      onToast('已删除设计稿', 'info')
    } catch (err) {
      onToast(err instanceof Error ? err.message : '删除失败', 'error')
    }
  }

  const handleDeleteVersion = async (v: DesignAssetVersion) => {
    if (!detail) return
    if (!window.confirm(`确认删除「${detail.name}」的 v${v.version_num}？已引用该版本的历史记录不受影响。`)) return
    try {
      await api.deleteDesignAssetVersion(v.id)
      await Promise.all([loadAssets(), loadDetail(detail.id)])
      onToast(`已删除版本 v${v.version_num}`, 'info')
    } catch (err) {
      onToast(err instanceof Error ? err.message : '删除版本失败', 'error')
    }
  }

  const isPickMode = mode === 'pick' || mode === 'deconstruct_pick'

  return (
    <div className="fixed inset-0 z-50 bg-black/65 backdrop-blur-sm flex items-center justify-center p-3 lg:p-5">
      <div
        className="w-[95vw] max-w-[1380px] h-[88vh] rounded-2xl border flex flex-col overflow-hidden shadow-2xl"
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
              <h2 className="text-sm font-semibold truncate">
                {mode === 'pick'
                  ? '从团队设计稿库选择参考图'
                  : mode === 'deconstruct_pick'
                    ? '从团队设计稿库选择拆解原图'
                    : '团队共享设计稿库'}
              </h2>
              <p className="text-[11px] truncate" style={{ color: 'var(--pf-text-muted)' }}>
                项目 → 文件夹两级归档 · 版本不可变自动递增（v1 / v2 / v3）· 软删不影响历史记录
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            <div className="relative">
              <Search className="w-3.5 h-3.5 absolute left-2.5 top-1/2 -translate-y-1/2" style={{ color: 'var(--pf-text-muted)' }} />
              <input
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="搜名称 / 标签 / 变更说明 / 上传人"
                className="pf-input pl-8 pr-2.5 py-1 text-xs w-60"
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
              onClick={() => {
                setDuplicateInfo(null)
                setUploadFile(null)
                setUploadName('')
                setUploadLabel('')
                setUploadNote('')
                setUploadMasterGoUrl('')
                setUploadOpen('create')
              }}
              className="pf-btn-primary px-3 py-1.5 text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-40"
            >
              <Upload className="w-3.5 h-3.5" />
              上传新设计稿
            </button>
            <button type="button" onClick={onClose} className="pf-btn-ghost p-1.5 cursor-pointer">
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        {/* 3-pane body */}
        <div className="flex-1 min-h-0 grid grid-cols-[240px_1fr_360px]">
          {/* Left: Project & Folder tree */}
          <aside
            className="border-r flex flex-col min-h-0"
            style={{ borderColor: 'var(--pf-border)', backgroundColor: 'var(--pf-bg-subtle)' }}
          >
            <div className="px-3 py-2 border-b flex items-center justify-between text-xs font-medium" style={{ borderColor: 'var(--pf-divider)' }}>
              <span style={{ color: 'var(--pf-text-secondary)' }}>项目</span>
              <button
                type="button"
                onClick={handleCreateProject}
                className="pf-btn px-1.5 py-0.5 text-[10px] inline-flex items-center gap-1 cursor-pointer"
              >
                <Plus className="w-3 h-3" /> 新建
              </button>
            </div>
            <div className="overflow-y-auto flex-1 p-2 space-y-1 text-xs">
              {projects.length === 0 ? (
                <div className="p-3 text-[11px] text-center" style={{ color: 'var(--pf-text-muted)' }}>
                  暂无项目，点「新建」创建首个共享项目
                </div>
              ) : (
                projects.map((p) => {
                  const active = p.id === selectedProjectId
                  return (
                    <div key={p.id} className="space-y-0.5">
                      <div
                        onClick={() => {
                          setSelectedProjectId(p.id)
                          setFolderFilter('all')
                        }}
                        className={`group flex items-center justify-between gap-1 px-2 py-1.5 rounded-lg cursor-pointer transition ${
                          active ? 'pf-btn-accent-soft font-medium' : 'hover:bg-[var(--pf-bg-card-hover)]'
                        }`}
                      >
                        <span className="truncate flex items-center gap-1">
                          <ChevronRight className={`w-3 h-3 shrink-0 transition ${active ? 'rotate-90' : ''}`} />
                          {p.name}
                        </span>
                        <div className="hidden group-hover:flex items-center gap-0.5 shrink-0" onClick={(e) => e.stopPropagation()}>
                          <button type="button" onClick={() => handleRenameProject(p)} className="p-0.5 hover:opacity-75 cursor-pointer" title="重命名">
                            <Pencil className="w-2.5 h-2.5" />
                          </button>
                          {p.can_delete && (
                            <button type="button" onClick={() => handleDeleteProject(p)} className="p-0.5 hover:opacity-75 cursor-pointer" style={{ color: 'var(--pf-danger-text)' }} title="删除">
                              <Trash2 className="w-2.5 h-2.5" />
                            </button>
                          )}
                        </div>
                      </div>

                      {active && (
                        <div className="pl-4 space-y-0.5">
                          <div className="flex items-center justify-between px-2 py-1 text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>
                            <span>文件夹</span>
                            <button type="button" onClick={handleCreateFolder} className="hover:underline inline-flex items-center gap-0.5 cursor-pointer" style={{ color: 'var(--pf-accent)' }}>
                              <FolderPlus className="w-3 h-3" /> 新建
                            </button>
                          </div>
                          {[
                            { id: 'all', label: '全部稿件' },
                            { id: 'uncategorized', label: '未分类' },
                          ].map((node) => (
                            <button
                              key={node.id}
                              type="button"
                              onClick={() => setFolderFilter(node.id)}
                              className={`w-full text-left px-2 py-1 rounded text-[11px] flex items-center gap-1.5 cursor-pointer ${
                                folderFilter === node.id ? 'font-semibold' : ''
                              }`}
                              style={{
                                backgroundColor: folderFilter === node.id ? 'var(--pf-bg-panel)' : 'transparent',
                                color: folderFilter === node.id ? 'var(--pf-accent-text)' : 'var(--pf-text-secondary)',
                              }}
                            >
                              <Folder className="w-3 h-3 shrink-0" />
                              <span className="truncate">{node.label}</span>
                            </button>
                          ))}
                          {folders.map((f) => (
                            <div
                              key={f.id}
                              onClick={() => setFolderFilter(f.id)}
                              className={`group px-2 py-1 rounded text-[11px] flex items-center justify-between gap-1 cursor-pointer ${
                                folderFilter === f.id ? 'font-semibold' : ''
                              }`}
                              style={{
                                backgroundColor: folderFilter === f.id ? 'var(--pf-bg-panel)' : 'transparent',
                                color: folderFilter === f.id ? 'var(--pf-accent-text)' : 'var(--pf-text-secondary)',
                              }}
                            >
                              <span className="truncate flex items-center gap-1.5">
                                <Folder className="w-3 h-3 shrink-0" />
                                <span className="truncate">{f.name}</span>
                              </span>
                              <div className="flex items-center gap-1 shrink-0">
                                <span className="text-[10px] font-mono opacity-60 group-hover:hidden">{f.asset_count}</span>
                                <span className="hidden group-hover:flex items-center gap-0.5" onClick={(e) => e.stopPropagation()}>
                                  <button type="button" onClick={() => handleRenameFolder(f)} className="p-0.5 cursor-pointer" title="重命名">
                                    <Pencil className="w-2.5 h-2.5" />
                                  </button>
                                  {f.can_delete && (
                                    <button type="button" onClick={() => handleDeleteFolder(f, false)} className="p-0.5 cursor-pointer" style={{ color: 'var(--pf-danger-text)' }} title="删除">
                                      <Trash2 className="w-2.5 h-2.5" />
                                    </button>
                                  )}
                                </span>
                              </div>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  )
                })
              )}
            </div>
          </aside>

          {/* Center: Asset Thumbnail Grid */}
          <main className="overflow-y-auto p-4 min-h-0" style={{ backgroundColor: 'var(--pf-bg-canvas)' }}>
            {loadingList ? (
              <div className="h-full flex items-center justify-center gap-2 text-xs" style={{ color: 'var(--pf-text-muted)' }}>
                <Loader2 className="w-4 h-4 animate-spin" /> 加载中...
              </div>
            ) : assets.length === 0 ? (
              <div className="h-full flex flex-col items-center justify-center text-center gap-2 text-xs" style={{ color: 'var(--pf-text-muted)' }}>
                <Images className="w-8 h-8 opacity-40" />
                <p>{query.trim() ? '未找到匹配的设计稿' : '当前目录暂无设计稿，点击右上角「上传新设计稿」添加'}</p>
              </div>
            ) : (
              <div className="grid grid-cols-2 lg:grid-cols-3 gap-3">
                {assets.map((asset) => {
                  const lv = asset.latest_version
                  const active = asset.id === activeAssetId
                  return (
                    <button
                      key={asset.id}
                      type="button"
                      onClick={() => setActiveAssetId(asset.id)}
                      className={`text-left rounded-xl border overflow-hidden transition cursor-pointer ${
                        active ? 'ring-2 ring-[var(--pf-accent)]' : 'hover:border-[var(--pf-border-strong)]'
                      }`}
                      style={{
                        borderColor: active ? 'var(--pf-accent)' : 'var(--pf-border)',
                        backgroundColor: 'var(--pf-bg-panel)',
                      }}
                    >
                      <div className="h-32 bg-black/20 relative flex items-center justify-center overflow-hidden">
                        {lv ? (
                          <img src={lv.thumb_url} alt={asset.name} className="w-full h-full object-contain" />
                        ) : null}
                        <span
                          className="absolute top-1.5 right-1.5 px-1.5 py-0.5 rounded text-[10px] font-mono font-semibold"
                          style={{ backgroundColor: 'var(--pf-accent)', color: '#fff' }}
                        >
                          v{asset.latest_version_num}
                        </span>
                        {lv?.version_label && (
                          <span
                            className="absolute top-1.5 left-1.5 px-1.5 py-0.5 rounded text-[10px]"
                            style={{ backgroundColor: 'rgba(0,0,0,0.68)', color: '#fff' }}
                          >
                            {lv.version_label}
                          </span>
                        )}
                      </div>
                      <div className="p-2.5 space-y-0.5">
                        <div className="text-xs font-medium truncate" style={{ color: 'var(--pf-text)' }}>
                          {asset.name}
                        </div>
                        <div className="text-[10px] flex items-center justify-between gap-1" style={{ color: 'var(--pf-text-muted)' }}>
                          <span className="truncate">{asset.folder_name}</span>
                          <span className="font-mono shrink-0">
                            {lv ? `${lv.width}×${lv.height}` : ''}
                          </span>
                        </div>
                      </div>
                    </button>
                  )
                })}
              </div>
            )}
          </main>

          {/* Right: Detail Drawer + Version Timeline + Actions */}
          <aside
            className="border-l flex flex-col min-h-0"
            style={{ borderColor: 'var(--pf-border)', backgroundColor: 'var(--pf-bg-panel)' }}
          >
            {loadingDetail ? (
              <div className="h-full flex items-center justify-center text-xs gap-2" style={{ color: 'var(--pf-text-muted)' }}>
                <Loader2 className="w-4 h-4 animate-spin" /> 加载详情...
              </div>
            ) : !detail ? (
              <div className="h-full flex items-center justify-center p-6 text-center text-xs" style={{ color: 'var(--pf-text-muted)' }}>
                点击左侧任意设计稿查看高清图、版本时间线与并排对比
              </div>
            ) : (
              <>
                <div className="p-3.5 border-b space-y-2 shrink-0" style={{ borderColor: 'var(--pf-divider)' }}>
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <h3 className="text-sm font-semibold truncate">{detail.name}</h3>
                      <p className="text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>
                        {detail.library_project_name} / {detail.folder_name} · 创建者 {detail.creator_ldap}
                      </p>
                    </div>
                    <div className="flex items-center gap-1 shrink-0">
                      <button type="button" onClick={handleRenameAsset} className="pf-btn p-1 cursor-pointer" title="重命名">
                        <Pencil className="w-3 h-3" />
                      </button>
                      {detail.can_delete && (
                        <button type="button" onClick={handleDeleteAsset} className="pf-btn p-1 cursor-pointer" style={{ color: 'var(--pf-danger-text)' }} title="删除">
                          <Trash2 className="w-3 h-3" />
                        </button>
                      )}
                    </div>
                  </div>
                  <div className="flex items-center gap-2 text-[11px]">
                    <span style={{ color: 'var(--pf-text-muted)' }}>文件夹：</span>
                    <select
                      value={detail.folder_id || 'uncategorized'}
                      onChange={(e) => handleMoveAsset(e.target.value)}
                      className="pf-input px-2 py-0.5 text-[11px] flex-1"
                    >
                      <option value="uncategorized">未分类</option>
                      {folders.map((f) => (
                        <option key={f.id} value={f.id}>{f.name}</option>
                      ))}
                    </select>
                  </div>
                </div>

                <div className="flex-1 overflow-y-auto p-3.5 space-y-3 text-xs">
                  {/* Preview */}
                  {selectedVersion && (
                    <div className="space-y-1.5">
                      <div
                        className="relative rounded-lg border bg-black/20 h-44 flex items-center justify-center overflow-hidden cursor-zoom-in"
                        style={{ borderColor: 'var(--pf-border)' }}
                        onClick={() =>
                          setZoomImage({
                            url: selectedVersion.image_url,
                            title: `${detail.name} v${selectedVersion.version_num}`,
                          })
                        }
                      >
                        <img src={selectedVersion.image_url} alt={detail.name} className="max-w-full max-h-full object-contain" />
                        <span className="absolute bottom-1.5 right-1.5 px-1.5 py-0.5 rounded bg-black/65 text-white text-[10px] inline-flex items-center gap-1">
                          <ZoomIn className="w-3 h-3" /> 1:1 放大
                        </span>
                      </div>
                      <div className="flex items-center justify-between text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>
                        <span className="font-mono">
                          v{selectedVersion.version_num} · {selectedVersion.width}×{selectedVersion.height} · {formatSize(selectedVersion.file_size)}
                        </span>
                        <span>{selectedVersion.uploader_ldap} · {formatDate(selectedVersion.created_at)}</span>
                      </div>
                    </div>
                  )}

                  {/* Actions for new version / compare */}
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => {
                        setDuplicateInfo(null)
                        setUploadFile(null)
                        setUploadLabel('')
                        setUploadNote('')
                        setUploadMasterGoUrl('')
                        setUploadOpen('append')
                      }}
                      className="pf-btn flex-1 py-1.5 text-[11px] font-medium inline-flex items-center justify-center gap-1 cursor-pointer"
                    >
                      <Upload className="w-3 h-3" /> 上传新版 (v{detail.latest_version_num + 1})
                    </button>
                    <button
                      type="button"
                      disabled={detail.versions.length < 2}
                      onClick={() => setCompareMode((v) => !v)}
                      className={`pf-btn px-2.5 py-1.5 text-[11px] inline-flex items-center gap-1 cursor-pointer disabled:opacity-40 ${
                        compareMode ? 'pf-btn-accent-soft' : ''
                      }`}
                    >
                      <ArrowLeftRight className="w-3 h-3" /> 对比
                    </button>
                  </div>

                  {/* Version Timeline */}
                  <div className="space-y-1.5">
                    <div className="text-[11px] font-medium" style={{ color: 'var(--pf-text-secondary)' }}>
                      版本时间线（{detail.versions.length}）
                    </div>
                    <div className="space-y-1.5">
                      {detail.versions.map((v) => {
                        const active = v.id === selectedVersion?.id
                        return (
                          <div
                            key={v.id}
                            onClick={() => setSelectedVersionId(v.id)}
                            className={`p-2 rounded-lg border cursor-pointer transition space-y-1 ${
                              active ? 'pf-btn-accent-soft' : ''
                            }`}
                            style={{ borderColor: active ? 'var(--pf-accent)' : 'var(--pf-divider)' }}
                          >
                            <div className="flex items-center justify-between gap-2">
                              <div className="flex items-center gap-1.5 min-w-0">
                                <span className="font-mono font-semibold text-xs">v{v.version_num}</span>
                                {v.is_latest && (
                                  <span className="pf-pill-success px-1.5 py-0.2 rounded text-[9px]">最新</span>
                                )}
                                {!v.is_latest && (
                                  <span className="pf-pill-warn px-1.5 py-0.2 rounded text-[9px]">非最新</span>
                                )}
                                {v.version_label && (
                                  <span className="px-1.5 py-0.2 rounded text-[9px] border" style={{ borderColor: 'var(--pf-border)' }}>
                                    {v.version_label}
                                  </span>
                                )}
                              </div>
                              {v.can_delete && (
                                <button
                                  type="button"
                                  onClick={(e) => {
                                    e.stopPropagation()
                                    handleDeleteVersion(v)
                                  }}
                                  className="p-0.5 hover:opacity-75 cursor-pointer"
                                  style={{ color: 'var(--pf-danger-text)' }}
                                  title="删除此版本（历史引用不断链）"
                                >
                                  <Trash2 className="w-3 h-3" />
                                </button>
                              )}
                            </div>
                            <div className="text-[11px] leading-snug" style={{ color: 'var(--pf-text-secondary)' }}>
                              {v.note || '未填写更新说明'}
                            </div>
                            <div className="text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>
                              {v.uploader_ldap} · {formatDate(v.created_at)}
                            </div>
                          </div>
                        )
                      })}
                    </div>
                  </div>
                </div>

                {/* Drawer Footer */}
                {selectedVersion && (
                  <div className="p-3 border-t flex items-center gap-2 shrink-0" style={{ borderColor: 'var(--pf-divider)', backgroundColor: 'var(--pf-bg-subtle)' }}>
                    {onDeconstructVersion && (
                      <button
                        type="button"
                        onClick={() => onDeconstructVersion({ asset: detail, version: selectedVersion })}
                        className="pf-btn px-2.5 py-1.5 text-xs inline-flex items-center gap-1 cursor-pointer whitespace-nowrap"
                      >
                        <Scissors className="w-3.5 h-3.5" />
                        用此版本拆图元
                      </button>
                    )}
                    {isPickMode && onPickVersion && (
                      <button
                        type="button"
                        onClick={() => onPickVersion({ asset: detail, version: selectedVersion })}
                        className="pf-btn-primary flex-1 py-1.5 text-xs font-medium inline-flex items-center justify-center gap-1 cursor-pointer whitespace-nowrap"
                      >
                        <Check className="w-3.5 h-3.5" />
                        {selectedVersion.is_latest
                          ? `选用 v${selectedVersion.version_num}`
                          : `引用历史版本 (v${selectedVersion.version_num})`}
                      </button>
                    )}
                  </div>
                )}
              </>
            )}
          </aside>
        </div>
      </div>

      {/* Upload / Append Version Sub-Modal */}
      {uploadOpen !== 'none' && (
        <div className="fixed inset-0 z-[60] bg-black/60 flex items-center justify-center p-4">
          <div
            className="w-full max-w-md rounded-xl border p-4 space-y-3 shadow-2xl text-xs"
            style={{ backgroundColor: 'var(--pf-bg-elevated)', borderColor: 'var(--pf-border-strong)' }}
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold">
                {uploadOpen === 'create'
                  ? '上传新设计稿 (v1)'
                  : `为「${detail?.name}」上传新版本 (v${(detail?.latest_version_num || 0) + 1})`}
              </h3>
              <button type="button" onClick={() => setUploadOpen('none')} className="p-1 cursor-pointer">
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="space-y-2.5">
              <div>
                <input
                  ref={uploadOpen === 'create' ? fileInputRef : versionInputRef}
                  type="file"
                  accept="image/png,image/jpeg,image/webp"
                  className="hidden"
                  onChange={(e) => {
                    const f = e.target.files?.[0] || null
                    setUploadFile(f)
                    if (f && uploadOpen === 'create' && !uploadName.trim()) {
                      setUploadName(f.name.replace(/\.[^.]+$/, '').slice(0, 80))
                    }
                    setDuplicateInfo(null)
                  }}
                />
                <button
                  type="button"
                  onClick={() => (uploadOpen === 'create' ? fileInputRef : versionInputRef).current?.click()}
                  className="pf-btn w-full py-2.5 border-dashed flex items-center justify-center gap-2 cursor-pointer"
                >
                  <Upload className="w-3.5 h-3.5" />
                  {uploadFile ? uploadFile.name : '选择 PNG / JPG / WebP（≤ 20MB）'}
                </button>
              </div>

              {uploadOpen === 'create' && (
                <div>
                  <label className="block mb-1" style={{ color: 'var(--pf-text-secondary)' }}>稿件名称</label>
                  <input
                    type="text"
                    value={uploadName}
                    onChange={(e) => setUploadName(e.target.value)}
                    placeholder="如：规则配置弹窗"
                    maxLength={120}
                    className="pf-input w-full px-2.5 py-1.5 text-xs"
                  />
                </div>
              )}

              <div>
                <label className="block mb-1" style={{ color: 'var(--pf-text-secondary)' }}>状态标签（可选）</label>
                <div className="flex flex-wrap gap-1.5">
                  {VERSION_LABELS.map((lbl) => (
                    <button
                      key={lbl || 'none'}
                      type="button"
                      onClick={() => setUploadLabel(lbl)}
                      className={`px-2.5 py-1 rounded text-[11px] border cursor-pointer ${
                        uploadLabel === lbl ? 'pf-btn-accent-soft font-medium' : 'pf-btn'
                      }`}
                    >
                      {lbl || '不标注'}
                    </button>
                  ))}
                </div>
              </div>

              <div>
                <label className="block mb-1" style={{ color: 'var(--pf-text-secondary)' }}>变更说明（≤80字，可选）</label>
                <input
                  type="text"
                  value={uploadNote}
                  onChange={(e) => setUploadNote(e.target.value)}
                  maxLength={80}
                  placeholder="留空则显示「未填写更新说明」"
                  className="pf-input w-full px-2.5 py-1.5 text-xs"
                />
              </div>

              <div>
                <label className="block mb-1" style={{ color: 'var(--pf-text-secondary)' }}>来源 MasterGo 链接（可选）</label>
                <input
                  type="text"
                  value={uploadMasterGoUrl}
                  onChange={(e) => setUploadMasterGoUrl(e.target.value)}
                  placeholder="https://mastergo.com/file/..."
                  className="pf-input w-full px-2.5 py-1.5 text-xs font-mono"
                />
              </div>

              {duplicateInfo && (
                <div className="pf-pill-warn rounded-lg p-2.5 space-y-2">
                  <div className="flex items-start gap-1.5">
                    <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-0.5" />
                    <span>{duplicateInfo.message}</span>
                  </div>
                  <div className="flex items-center justify-end gap-2">
                    <button
                      type="button"
                      onClick={() => {
                        setUploadOpen('none')
                        if (duplicateInfo.existing_project_id) {
                          setSelectedProjectId(duplicateInfo.existing_project_id)
                        }
                        setActiveAssetId(duplicateInfo.existing_asset_id)
                        setDuplicateInfo(null)
                      }}
                      className="pf-btn px-2 py-1 text-[11px] cursor-pointer"
                    >
                      查看已有稿件
                    </button>
                    <button
                      type="button"
                      disabled={uploading}
                      onClick={() => submitUpload(duplicateInfo.retryAction, true)}
                      className="pf-btn-primary px-2 py-1 text-[11px] cursor-pointer"
                    >
                      仍要另存
                    </button>
                  </div>
                </div>
              )}
            </div>

            <div className="flex items-center justify-end gap-2 pt-1">
              <button type="button" onClick={() => setUploadOpen('none')} className="pf-btn px-3 py-1.5 cursor-pointer">
                取消
              </button>
              <button
                type="button"
                disabled={uploading || !uploadFile}
                onClick={() => submitUpload(uploadOpen, false)}
                className="pf-btn-primary px-3.5 py-1.5 font-medium inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-45"
              >
                {uploading && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                确认上传
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Non-empty Folder Delete Confirmation */}
      {confirmDeleteFolder && (
        <div className="fixed inset-0 z-[60] bg-black/60 flex items-center justify-center p-4">
          <div
            className="w-full max-w-sm rounded-xl border p-4 space-y-3 shadow-2xl text-xs"
            style={{ backgroundColor: 'var(--pf-bg-elevated)', borderColor: 'var(--pf-border-strong)' }}
          >
            <h3 className="text-sm font-semibold">删除非空文件夹「{confirmDeleteFolder.folder.name}」</h3>
            <p style={{ color: 'var(--pf-text-secondary)' }}>
              该文件夹下还有 {confirmDeleteFolder.count} 份设计稿。是否将其移入「未分类」后删除该文件夹？
            </p>
            <div className="flex justify-end gap-2">
              <button type="button" onClick={() => setConfirmDeleteFolder(null)} className="pf-btn px-3 py-1.5 cursor-pointer">
                取消
              </button>
              <button
                type="button"
                onClick={() => handleDeleteFolder(confirmDeleteFolder.folder, true)}
                className="pf-btn-primary px-3 py-1.5 font-medium cursor-pointer"
              >
                移入未分类并删除
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Side-by-Side Compare Modal */}
      {compareMode && detail && compareLeft && compareRight && (
        <div className="fixed inset-0 z-[60] bg-black/80 flex items-center justify-center p-4" onClick={() => setCompareMode(false)}>
          <div
            className="w-[92vw] max-w-6xl h-[82vh] rounded-2xl border flex flex-col overflow-hidden"
            style={{ backgroundColor: 'var(--pf-bg-panel)', borderColor: 'var(--pf-border-strong)' }}
            onClick={(e) => e.stopPropagation()}
          >
            <div className="px-4 py-2.5 border-b flex items-center justify-between text-xs" style={{ borderColor: 'var(--pf-divider)' }}>
              <span className="font-semibold">版本并排对比 · {detail.name}</span>
              <button type="button" onClick={() => setCompareMode(false)} className="p-1 cursor-pointer">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="flex-1 min-h-0 grid grid-cols-2 gap-3 p-3">
              {[
                { label: '左图', val: compareLeftId, setVal: setCompareLeftId, ver: compareLeft },
                { label: '右图', val: compareRightId, setVal: setCompareRightId, ver: compareRight },
              ].map((side) => (
                <div key={side.label} className="flex flex-col min-h-0 border rounded-xl overflow-hidden" style={{ borderColor: 'var(--pf-border)' }}>
                  <div className="px-3 py-2 border-b flex items-center justify-between text-xs" style={{ borderColor: 'var(--pf-divider)', backgroundColor: 'var(--pf-bg-subtle)' }}>
                    <select
                      value={side.val || ''}
                      onChange={(e) => side.setVal(e.target.value)}
                      className="pf-input px-2 py-0.5 text-xs font-mono"
                    >
                      {detail.versions.map((v) => (
                        <option key={v.id} value={v.id}>
                          v{v.version_num}{v.is_latest ? ' (最新)' : ''} · {v.note || '未填写更新说明'}
                        </option>
                      ))}
                    </select>
                    <span className="text-[10px] font-mono" style={{ color: 'var(--pf-text-muted)' }}>
                      {side.ver.width}×{side.ver.height}
                    </span>
                  </div>
                  <div
                    className="flex-1 overflow-auto bg-black/25 flex items-center justify-center p-2 cursor-zoom-in"
                    onClick={() => setZoomImage({ url: side.ver.image_url, title: `${detail.name} v${side.ver.version_num}` })}
                  >
                    <img src={side.ver.image_url} alt={`v${side.ver.version_num}`} className="max-w-full max-h-full object-contain" />
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* 1:1 Lightbox */}
      {zoomImage && (
        <div
          className="fixed inset-0 z-[70] bg-black/85 flex flex-col items-center justify-center p-4"
          onClick={() => setZoomImage(null)}
        >
          <div className="w-full max-w-[94vw] flex items-center justify-between text-white text-xs mb-2">
            <span>{zoomImage.title}（1:1 原始比例，可滚动查看）</span>
            <button type="button" onClick={() => setZoomImage(null)} className="p-1.5 rounded bg-white/15 hover:bg-white/25 cursor-pointer">
              <X className="w-4 h-4" />
            </button>
          </div>
          <div className="max-w-[94vw] max-h-[85vh] overflow-auto rounded-lg border border-white/20 bg-black/50 p-2" onClick={(e) => e.stopPropagation()}>
            <img src={zoomImage.url} alt={zoomImage.title} className="max-w-none" />
          </div>
        </div>
      )}
    </div>
  )
}
