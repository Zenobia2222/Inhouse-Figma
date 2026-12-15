import React, { useCallback, useEffect, useRef, useState } from 'react'
import { Loader2 } from 'lucide-react'
import { api, ApiError, subscribeRunStream } from './api'
import { ApiKeyModal } from './components/ApiKeyModal'
import { ChatTracePane } from './components/ChatTracePane'
import { DesignDeconstructModal } from './components/DesignDeconstructModal'
import { ElementLibraryModal } from './components/ElementLibraryModal'
import { ImportHtmlModal } from './components/ImportHtmlModal'
import { SfsGeneratorModal } from './components/SfsGeneratorModal'
import { HtmlStudioHost } from './components/HtmlStudioHost'
import { LoginPage } from './components/LoginPage'
import { PreviewCanvas } from './components/PreviewCanvas'
import { loadV0DirectPrompt, PromptConfigModal } from './components/PromptConfigModal'
import { StudioRailAndNav } from './components/StudioRailAndNav'
import { TopBar } from './components/TopBar'
import {
  VIEWPORT_PRESETS,
  type CroppedAssetOut,
  type ExperimentProfile,
  type ImportHtmlOut,
  type Project,
  type ProjectDesign,
  type ProjectPage,
  type ProjectVersion,
  type RunItem,
  type RuntimeConfig,
  type SelectedCanvasTarget,
  type SharedElement,
  type ShellTheme,
  type UserApiKeyStatus,
  type UserInfo,
  type ViewportSpec,
} from './types'

interface ToastItem {
  id: number
  message: string
  tone: 'info' | 'success' | 'error'
}

const SPLIT_STORAGE_KEY = 'protoforge_split_ratio_v2'
const SIDEBAR_STORAGE_KEY = 'protoforge_sidebar_open_v1'
const LAST_PROJECT_KEY = 'protoforge_last_project_v1'
const LAST_PAGE_KEY = 'protoforge_last_page_v1'

function pickDefaultPage(proj: Project | null, preferredPageId?: string | null): ProjectPage | null {
  if (!proj || !proj.pages || proj.pages.length === 0) return null
  if (preferredPageId) {
    const matched = proj.pages.find((pg) => pg.id === preferredPageId)
    if (matched) return matched
  }
  return proj.pages.find((pg) => pg.page_type === 'screen') || proj.pages[0]
}

function computeAspectPreservingViewport(origW: number, origH: number): { width: number; height: number } {
  if (!origW || !origH || origW <= 0 || origH <= 0) {
    return { width: 1440, height: 900 }
  }
  const ratio = origH / origW
  if (origW >= origH) {
    const width = 1440
    const height = Math.max(600, Math.min(1200, Math.round(width * ratio)))
    return { width, height }
  }
  const width = ratio >= 1.6 ? 390 : 768
  const height = Math.max(640, Math.min(1400, Math.round(width * ratio)))
  return { width, height }
}

export default function App() {
  const [authChecked, setAuthChecked] = useState(false)
  const [user, setUser] = useState<UserInfo | null>(null)
  const [runtimeConfig, setRuntimeConfig] = useState<RuntimeConfig | null>(null)
  const [byokStatus, setByokStatus] = useState<UserApiKeyStatus | null>(null)
  const [profiles, setProfiles] = useState<ExperimentProfile[]>([])
  const [selectedProfileId, setSelectedProfileId] = useState<string>('clinical-dark')
  const [shellTheme, setShellTheme] = useState<ShellTheme>(() => {
    const saved = localStorage.getItem('protoforge_shell_theme_v3') || localStorage.getItem('protoforge_shell_theme_v2')
    if (saved === 'dark' || saved === 'clinical-dark' || saved === 'linear-dark') return 'dark'
    return 'light'
  })
  const [sharedElements, setSharedElements] = useState<SharedElement[]>([])

  const [projects, setProjects] = useState<Project[]>([])
  const [activeProjectId, setActiveProjectId] = useState<string | null>(null)
  const [activePageId, setActivePageId] = useState<string | null>(null)
  const [selectedSourcePageIds, setSelectedSourcePageIds] = useState<string[]>([])
  const [versions, setVersions] = useState<ProjectVersion[]>([])
  const [selectedVersion, setSelectedVersion] = useState<number | null>(null)
  const [previewHtml, setPreviewHtml] = useState<string>('')
  const [loadingPreview, setLoadingPreview] = useState(false)
  const [runs, setRuns] = useState<RunItem[]>([])

  const [viewport, setViewport] = useState<ViewportSpec>(VIEWPORT_PRESETS[0])
  const [promptDraft, setPromptDraft] = useState('')
  const [attachedElements, setAttachedElements] = useState<SharedElement[]>([])
  const [attachedPrivateAssets, setAttachedPrivateAssets] = useState<CroppedAssetOut[]>([])
  const [selectedCanvasTargets, setSelectedCanvasTargets] = useState<SelectedCanvasTarget[]>([])
  const [deselectTargetSignal, setDeselectTargetSignal] = useState<{ pf_id: string; seq: number } | null>(null)
  const [referenceImage, setReferenceImage] = useState<{ hash: string; url: string } | null>(null)
  const [projectDesigns, setProjectDesigns] = useState<ProjectDesign[]>([])
  const [selectedDesignIds, setSelectedDesignIds] = useState<string[]>([])
  const [uploadingDesigns, setUploadingDesigns] = useState(false)
  const [sseState, setSseState] = useState<'idle' | 'connected' | 'reconnecting'>('idle')

  // Collapsible Project -> Page sidebar state
  const [sidebarOpen, setSidebarOpen] = useState<boolean>(() => {
    const saved = localStorage.getItem(SIDEBAR_STORAGE_KEY)
    return saved === null ? true : saved === '1'
  })
  const [createFormOpen, setCreateFormOpen] = useState(false)
  const [elementModalMode, setElementModalMode] = useState<'pick' | 'manage' | null>(null)
  const [deconstructModalOpen, setDeconstructModalOpen] = useState(false)
  const [byokModalOpen, setByokModalOpen] = useState(false)
  const [promptModalOpen, setPromptModalOpen] = useState(false)
  const [importModalOpen, setImportModalOpen] = useState(false)
  const [htmlStudioOpen, setHtmlStudioOpen] = useState(false)
  const [sfsTargets, setSfsTargets] = useState<SelectedCanvasTarget[] | null>(null)

  // Resizable split-pane ratio (left artboard canvas % of main stage)
  const [leftRatio, setLeftRatio] = useState<number>(() => {
    const saved = Number(localStorage.getItem(SPLIT_STORAGE_KEY))
    return saved >= 35 && saved <= 80 ? saved : 66
  })
  const splitContainerRef = useRef<HTMLDivElement | null>(null)
  const draggingRef = useRef(false)
  const sseUnsubRef = useRef<(() => void) | null>(null)
  const pageRequest = useRef(0)
  const previewRequest = useRef(0)

  const [toasts, setToasts] = useState<ToastItem[]>([])
  const toast = useCallback((message: string, tone: 'info' | 'success' | 'error' = 'info') => {
    const id = Date.now() + Math.random()
    setToasts((prev) => [...prev.slice(-3), { id, message, tone }])
    window.setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id))
    }, 4200)
  }, [])

  useEffect(() => {
    const root = document.documentElement
    root.classList.add('pf-theme-switching')
    root.setAttribute('data-theme', shellTheme)
    root.classList.toggle('dark', shellTheme === 'dark')
    localStorage.setItem('protoforge_shell_theme_v3', shellTheme)
    const raf = requestAnimationFrame(() => {
      root.classList.remove('pf-theme-switching')
    })
    return () => cancelAnimationFrame(raf)
  }, [shellTheme])

  useEffect(() => {
    localStorage.setItem(SIDEBAR_STORAGE_KEY, sidebarOpen ? '1' : '0')
  }, [sidebarOpen])

  const activeProject = projects.find((p) => p.id === activeProjectId) || null
  const activePage =
    activeProject?.pages?.find((pg) => pg.id === activePageId) || pickDefaultPage(activeProject) || null

  // 1. Check session on mount
  useEffect(() => {
    api
      .me()
      .then((u) => setUser(u))
      .catch(() => setUser(null))
      .finally(() => setAuthChecked(true))
  }, [])

  // 2. Load bootstrap data once authenticated
  const refreshSharedElements = useCallback(async () => {
    try {
      const list = await api.listElements()
      setSharedElements(list)
    } catch {
      // ignore
    }
  }, [])

  const loadWorkspaceBootstrap = useCallback(async () => {
    try {
      const [cfg, byok, profs, prjs, elems] = await Promise.all([
        api.getRuntimeConfig(),
        api.getUserApiKey(),
        api.listProfiles(),
        api.listProjects(),
        api.listElements(),
      ])
      setRuntimeConfig(cfg)
      setByokStatus(byok)
      setProfiles(profs)
      setProjects(prjs)
      setSharedElements(elems)
      if (prjs.length > 0) {
        const lastId = localStorage.getItem(LAST_PROJECT_KEY)
        const lastPageId = localStorage.getItem(LAST_PAGE_KEY)
        const target = prjs.find((p) => p.id === lastId) || prjs[0]
        const targetPage = pickDefaultPage(target, lastPageId)
        setActiveProjectId(target.id)
        setActivePageId(targetPage?.id ?? null)
      } else {
        setActiveProjectId(null)
        setActivePageId(null)
        setSidebarOpen(true)
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setUser(null)
      }
    }
  }, [])

  useEffect(() => {
    if (user) {
      loadWorkspaceBootstrap()
    }
  }, [user, loadWorkspaceBootstrap])

  // 3. Load preview HTML for selected version (Page-scoped)
  const loadVersionPreview = useCallback(
    async (pageId: string, versionNum: number | null) => {
      const requestId = ++previewRequest.current
      setPreviewHtml('')
      setSelectedCanvasTargets([])
      if (!pageId || !versionNum || versionNum <= 0) {
        setLoadingPreview(false)
        return
      }
      setLoadingPreview(true)
      try {
        const html = await api.getPageVersionPreviewHtml(pageId, versionNum)
        if (requestId === previewRequest.current) setPreviewHtml(html)
      } catch (err) {
        if (requestId === previewRequest.current) toast(err instanceof Error ? err.message : '加载预览失败', 'error')
      } finally {
        if (requestId === previewRequest.current) setLoadingPreview(false)
      }
    },
    [toast],
  )

  // 4. Attach SSE stream with `afterSeq` catch-up (Page-scoped)
  const attachToRunStream = useCallback(
    (pageId: string, runId: string, afterSeq: number) => {
      const requestId = pageRequest.current
      sseUnsubRef.current?.()
      setSseState('connected')

      sseUnsubRef.current = subscribeRunStream(runId, afterSeq, {
        onConnectionChange: (st) => setSseState(st),
        onTrace: (ev) => {
          setRuns((prev) =>
            prev.map((r) => {
              if (r.id !== runId) return r
              if (r.events.some((existing) => existing.seq === ev.seq)) return r
              return { ...r, events: [...r.events, ev].sort((a, b) => a.seq - b.seq) }
            }),
          )
        },
        onDone: async (donePayload) => {
          setSseState('idle')
          setRuns((prev) =>
            prev.map((r) =>
              r.id === runId
                ? {
                    ...r,
                    status: donePayload.status,
                    result_version: donePayload.result_version,
                    error_message_safe: donePayload.error_message_safe,
                    finished_at: new Date().toISOString(),
                  }
                : r,
            ),
          )

          try {
            const [freshProjects, freshVersions] = await Promise.all([
              api.listProjects(),
              api.listPageVersions(pageId),
            ])
            if (requestId !== pageRequest.current) return
            setProjects(freshProjects)
            setVersions(freshVersions)
            if (donePayload.status === 'success' && donePayload.result_version) {
              setSelectedVersion(donePayload.result_version)
              await loadVersionPreview(pageId, donePayload.result_version)
              toast(`已生成并落盘新版本 V${donePayload.result_version}`, 'success')
            } else if (donePayload.status === 'timeout') {
              toast('任务超过硬超时限制，已自动还原上一版', 'error')
            } else if (donePayload.status === 'failed') {
              toast('生成校验未通过，上一版本已自动保留完好', 'error')
            }
          } catch {
            // ignore secondary refresh error
          }
        },
      })
    },
    [loadVersionPreview, toast],
  )

  // 5. Load active page state & auto-resume running SSE
  const loadPageState = useCallback(
    async (projectId: string, pageId: string) => {
      const requestId = ++pageRequest.current
      sseUnsubRef.current?.()
      sseUnsubRef.current = null
      setSseState('idle')
      localStorage.setItem(LAST_PROJECT_KEY, projectId)
      localStorage.setItem(LAST_PAGE_KEY, pageId)

      setProjectDesigns([])
      setSelectedDesignIds([])
      setSelectedSourcePageIds([])
      setSelectedCanvasTargets([])
      try {
        const [proj, vers, runList, designList] = await Promise.all([
          api.getProject(projectId),
          api.listPageVersions(pageId),
          api.listPageRuns(pageId),
          api.listPageDesigns(pageId).catch(() => []),
        ])
        if (requestId !== pageRequest.current) return
        setProjects((prev) => prev.map((p) => (p.id === proj.id ? proj : p)))
        setVersions(vers)
        setRuns(runList)
        setProjectDesigns(designList)

        const targetPage = proj.pages?.find((pg) => pg.id === pageId) || pickDefaultPage(proj)
        const targetVer =
          (targetPage?.baseline_version ?? 0) > 0
            ? targetPage!.baseline_version
            : vers.length > 0
              ? vers[0].version_num
              : null
        setSelectedVersion(targetVer)
        await loadVersionPreview(pageId, targetVer)
        if (requestId !== pageRequest.current) return

        const runningRun = runList.find((r) => r.status === 'running')
        if (runningRun) {
          const lastSeq = runningRun.events.reduce((mx, e) => Math.max(mx, e.seq), 0)
          attachToRunStream(pageId, runningRun.id, lastSeq)
        }
      } catch (err) {
        toast(err instanceof Error ? err.message : '加载页面数据失败', 'error')
      }
    },
    [attachToRunStream, loadVersionPreview, toast],
  )

  const effectivePageId = activePage?.id ?? null

  useEffect(() => {
    setSfsTargets(null)
    setHtmlStudioOpen(false)
    setVersions([])
    setRuns([])
    setSelectedVersion(null)
    setPreviewHtml('')
    setLoadingPreview(false)
  }, [activeProjectId, effectivePageId])

  useEffect(() => {
    if (activeProjectId && effectivePageId) {
      loadPageState(activeProjectId, effectivePageId)
    } else {
      setProjectDesigns([])
    }
    return () => {
      pageRequest.current++
      previewRequest.current++
      sseUnsubRef.current?.()
    }
  }, [activeProjectId, effectivePageId, loadPageState])

  // Draggable split-pane mouse handlers
  useEffect(() => {
    const onMove = (e: MouseEvent) => {
      if (!draggingRef.current || !splitContainerRef.current) return
      const rect = splitContainerRef.current.getBoundingClientRect()
      const pct = ((e.clientX - rect.left) / rect.width) * 100
      const clamped = Math.min(80, Math.max(35, pct))
      setLeftRatio(clamped)
      localStorage.setItem(SPLIT_STORAGE_KEY, String(Math.round(clamped)))
    }
    const onUp = () => {
      draggingRef.current = false
      document.body.style.cursor = ''
      document.body.style.userSelect = ''
    }
    window.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup', onUp)
    return () => {
      window.removeEventListener('mousemove', onMove)
      window.removeEventListener('mouseup', onUp)
    }
  }, [])

  // Actions
  const handleSelectProject = (projectId: string) => {
    const target = projects.find((p) => p.id === projectId) || null
    setActiveProjectId(projectId)
    const defaultPg = pickDefaultPage(target)
    setActivePageId(defaultPg?.id ?? null)
  }

  const handleSelectPage = (projectId: string, pageId: string) => {
    setActiveProjectId(projectId)
    setActivePageId(pageId)
  }

  const handleCreateProject = async (name: string) => {
    try {
      const created = await api.createProject(name)
      setProjects((prev) => [created, ...prev])
      setActiveProjectId(created.id)
      setActivePageId(pickDefaultPage(created)?.id ?? null)
      toast(`已创建项目「${created.name}」`, 'success')
    } catch (err) {
      toast(err instanceof Error ? err.message : '创建项目失败', 'error')
    }
  }

  const handleRenameProject = async (id: string, name: string) => {
    try {
      const updated = await api.renameProject(id, name)
      setProjects((prev) => prev.map((p) => (p.id === id ? updated : p)))
      toast('项目已重命名', 'success')
    } catch (err) {
      toast(err instanceof Error ? err.message : '重命名失败', 'error')
    }
  }

  const handleDeleteProject = async (id: string) => {
    try {
      await api.deleteProject(id)
      setProjects((prev) => {
        const rest = prev.filter((p) => p.id !== id)
        if (activeProjectId === id) {
          const nextProj = rest[0] ?? null
          setActiveProjectId(nextProj?.id ?? null)
          setActivePageId(pickDefaultPage(nextProj)?.id ?? null)
        }
        return rest
      })
      toast('项目已删除', 'info')
    } catch (err) {
      toast(err instanceof Error ? err.message : '删除项目失败', 'error')
    }
  }

  const handleCreatePage = async (projectId: string, name: string) => {
    try {
      const created = await api.createPage(projectId, name)
      const freshProj = await api.getProject(projectId)
      setProjects((prev) => prev.map((p) => (p.id === freshProj.id ? freshProj : p)))
      setActiveProjectId(projectId)
      setActivePageId(created.id)
      toast(`已新建页面「${created.name}」`, 'success')
    } catch (err) {
      toast(err instanceof Error ? err.message : '新建页面失败', 'error')
    }
  }

  const handleRenamePage = async (pageId: string, name: string) => {
    try {
      const updated = await api.renamePage(pageId, name)
      setProjects((prev) =>
        prev.map((p) =>
          p.id === updated.project_id
            ? { ...p, pages: p.pages.map((pg) => (pg.id === updated.id ? updated : pg)) }
            : p,
        ),
      )
      toast('页面已重命名', 'success')
    } catch (err) {
      toast(err instanceof Error ? err.message : '重命名页面失败', 'error')
    }
  }

  const handleDeletePage = async (pageId: string) => {
    try {
      await api.deletePage(pageId)
      const freshProjects = await api.listProjects()
      setProjects(freshProjects)
      setSelectedSourcePageIds((prev) => prev.filter((id) => id !== pageId))
      if (effectivePageId === pageId && activeProjectId) {
        const nextProj = freshProjects.find((p) => p.id === activeProjectId) || null
        setActivePageId(pickDefaultPage(nextProj)?.id ?? null)
      }
      toast('页面已删除', 'info')
    } catch (err) {
      toast(err instanceof Error ? err.message : '删除页面失败', 'error')
    }
  }

  const handleToggleSourcePage = (pageId: string) => {
    setSelectedSourcePageIds((prev) =>
      prev.includes(pageId) ? prev.filter((id) => id !== pageId) : [...prev, pageId],
    )
  }

  const handleSelectVersion = (v: number) => {
    setSelectedVersion(v)
    if (effectivePageId) {
      loadVersionPreview(effectivePageId, v)
    }
  }

  const handleSetBaseline = async (v: number) => {
    if (!effectivePageId) return
    try {
      const updatedPage = await api.setPageBaseline(effectivePageId, v)
      setProjects((prev) =>
        prev.map((p) =>
          p.id === updatedPage.project_id
            ? { ...p, pages: p.pages.map((pg) => (pg.id === updatedPage.id ? updatedPage : pg)) }
            : p,
        ),
      )
      toast(`已将 V${v} 设为当前修改基线（保留历史对话上下文）`, 'success')
    } catch (err) {
      toast(err instanceof Error ? err.message : '切换基线失败', 'error')
    }
  }

  const handleSubmitPrompt = async (
    prompt: string,
    elementIds: string[],
    mode: 'auto' | 'revise' | 'create' = 'auto',
    overrides?: {
      privateAssets?: CroppedAssetOut[]
      referenceImageHash?: string | null
      viewportWidth?: number
      viewportHeight?: number
      baseVersion?: number
      skipAutoMatch?: boolean
    },
  ) => {
    if (!activeProjectId || !activePage) return
    try {
      const isFlow = activePage.page_type === 'flow'
      const baseVer = overrides?.baseVersion ?? selectedVersion ?? activePage.baseline_version ?? 0
      const effectivePrivate = overrides?.privateAssets ?? attachedPrivateAssets
      const effectiveRefHash =
        overrides && 'referenceImageHash' in overrides
          ? overrides.referenceImageHash ?? null
          : referenceImage?.hash ?? null
      const hasExplicitAssets =
        Boolean(overrides?.skipAutoMatch) || elementIds.length > 0 || effectivePrivate.length > 0
      const newRun = await api.createPageRun(activePage.id, prompt, elementIds, {
        mode,
        viewport_width: overrides?.viewportWidth ?? viewport.width,
        viewport_height: overrides?.viewportHeight ?? viewport.height,
        base_version: baseVer,
        auto_match_elements: !hasExplicitAssets,
        profile_id: selectedProfileId,
        private_assets: effectivePrivate.map((pa) => ({
          crop_hash: pa.crop_hash,
          name: pa.name,
          category: pa.category,
          appearance_desc: pa.appearance_desc,
          effect_desc: pa.effect_desc,
          interaction_desc: pa.interaction_desc,
          base_width: pa.base_width,
          base_height: pa.base_height,
          bbox_rel: pa.bbox_rel,
        })),
        reference_image_hash: isFlow ? null : effectiveRefHash,
        reference_image_hashes: isFlow
          ? []
          : projectDesigns
              .filter((d) => selectedDesignIds.includes(d.id))
              .map((d) => d.image_hash),
        source_page_ids: isFlow ? selectedSourcePageIds : [],
        target_components: selectedCanvasTargets,
      })
      setPromptDraft('')
      setAttachedElements([])
      setAttachedPrivateAssets([])
      setSelectedCanvasTargets([])
      setDeselectTargetSignal({ pf_id: '__ALL__', seq: Date.now() })
      setReferenceImage(null)
      setSelectedDesignIds([])
      setRuns((prev) => [...prev, newRun])
      setProjects((prev) =>
        prev.map((p) =>
          p.id === activeProjectId
            ? {
                ...p,
                is_running: true,
                active_run_id: newRun.id,
                pages: p.pages.map((pg) =>
                  pg.id === activePage.id
                    ? { ...pg, is_running: true, active_run_id: newRun.id, pending_revert_note: null }
                    : pg,
                ),
              }
            : p,
        ),
      )
      attachToRunStream(activePage.id, newRun.id, 0)
    } catch (err) {
      if (err instanceof ApiError && err.status === 400 && err.message.includes('API_KEY_REQUIRED')) {
        toast('请先配置您的个人 API Key 后再生成', 'error')
        setByokModalOpen(true)
        return
      }
      if (err instanceof ApiError && err.status === 429) {
        toast('当前并发请求过多，请稍后重试', 'error')
        return
      }
      toast(err instanceof Error ? err.message : '提交任务失败', 'error')
    }
  }

  const handleUploadProjectDesigns = async (files: File[]) => {
    if (!effectivePageId || files.length === 0) return
    setUploadingDesigns(true)
    try {
      const created = await api.uploadPageDesigns(effectivePageId, files)
      setProjectDesigns((prev) => [...prev, ...created])
      toast(`已上传 ${created.length} 张设计稿至本页设计稿池`, 'success')
    } catch (err) {
      toast(err instanceof Error ? err.message : '上传设计稿失败', 'error')
    } finally {
      setUploadingDesigns(false)
    }
  }

  const handleToggleSelectDesign = (designId: string) => {
    setSelectedDesignIds((prev) =>
      prev.includes(designId) ? prev.filter((id) => id !== designId) : [...prev, designId],
    )
  }

  const handleRenameProjectDesign = async (designId: string, name: string) => {
    if (!effectivePageId) return
    try {
      const updated = await api.renamePageDesign(effectivePageId, designId, name)
      setProjectDesigns((prev) => prev.map((d) => (d.id === updated.id ? updated : d)))
      toast('设计稿已重命名', 'success')
    } catch (err) {
      toast(err instanceof Error ? err.message : '重命名失败', 'error')
    }
  }

  const handleDeleteProjectDesign = async (designId: string) => {
    if (!effectivePageId) return
    try {
      await api.deletePageDesign(effectivePageId, designId)
      setProjectDesigns((prev) => prev.filter((d) => d.id !== designId))
      setSelectedDesignIds((prev) => prev.filter((id) => id !== designId))
      toast('已移除设计稿', 'info')
    } catch (err) {
      toast(err instanceof Error ? err.message : '删除设计稿失败', 'error')
    }
  }

  const handleCancelRun = async (runId: string) => {
    try {
      await api.cancelRun(runId)
      toast('已发送停止指令，正在安全中止任务...', 'info')
    } catch (err) {
      toast(err instanceof Error ? err.message : '停止任务失败', 'error')
    }
  }

  const handleRetryRun = async (run: RunItem) => {
    if (!activeProjectId || !effectivePageId) return
    try {
      const newRun = await api.retryRun(run.id)
      setRuns((prev) => [...prev, newRun])
      setProjects((prev) =>
        prev.map((p) =>
          p.id === activeProjectId
            ? {
                ...p,
                is_running: true,
                active_run_id: newRun.id,
                pages: p.pages.map((pg) =>
                  pg.id === effectivePageId ? { ...pg, is_running: true, active_run_id: newRun.id } : pg,
                ),
              }
            : p,
        ),
      )
      attachToRunStream(effectivePageId, newRun.id, 0)
    } catch (err) {
      if (err instanceof ApiError && err.status === 400 && err.message.includes('API_KEY_REQUIRED')) {
        toast('请先配置您的个人 API Key 后再生成', 'error')
        setByokModalOpen(true)
        return
      }
      toast(err instanceof Error ? err.message : '重试失败', 'error')
    }
  }

  const handleExcludeElementAndRetry = async (runId: string, elementId: string) => {
    if (!activeProjectId || !effectivePageId) return
    try {
      const newRun = await api.retryRun(runId, [elementId])
      setRuns((prev) => [...prev, newRun])
      setProjects((prev) =>
        prev.map((p) =>
          p.id === activeProjectId
            ? {
                ...p,
                is_running: true,
                active_run_id: newRun.id,
                pages: p.pages.map((pg) =>
                  pg.id === effectivePageId ? { ...pg, is_running: true, active_run_id: newRun.id } : pg,
                ),
              }
            : p,
        ),
      )
      toast('已剔除该图元，正在基于原基线重新生成...', 'info')
      attachToRunStream(effectivePageId, newRun.id, 0)
    } catch (err) {
      toast(err instanceof Error ? err.message : '剔除重跑失败', 'error')
    }
  }

  const handleRepairRuntimeError = async (errMsg: string) => {
    if (!activeProject || !activePage || activePage.is_running) return
    await handleSubmitPrompt(
      `当前预览版本在运行时触发了浏览器脚本异常：${errMsg}。请先读取 index.html 定位并修复该脚本错误，保持原有高保真布局、样式与交互不变。`,
      [],
      'revise',
    )
  }

  const handleImportedHtml = async (res: ImportHtmlOut) => {
    setImportModalOpen(false)
    setProjects((prev) => prev.map((p) => (p.id === res.project.id ? res.project : p)))
    setVersions((prev) => [res.version, ...prev.filter((v) => v.version_num !== res.version.version_num)])
    setSelectedVersion(res.version.version_num)
    const targetPageId = res.page?.id ?? effectivePageId
    if (targetPageId) {
      await loadVersionPreview(targetPageId, res.version.version_num)
    }
    toast(`已导入为 V${res.version.version_num}，可直接预览并继续 AI 迭代`, 'success')
  }

  const handleLogout = async () => {
    sseUnsubRef.current?.()
    await api.logout().catch(() => {})
    setUser(null)
    setProjects([])
    setActiveProjectId(null)
    setActivePageId(null)
    setSelectedSourcePageIds([])
    setRuns([])
    setVersions([])
    setPreviewHtml('')
  }

  if (!authChecked) {
    return (
      <div className="pf-app h-screen w-screen flex items-center justify-center gap-2.5 text-sm">
        <Loader2 className="w-5 h-5 animate-spin" style={{ color: 'var(--pf-accent)' }} />
        正在校验会话...
      </div>
    )
  }

  if (!user) {
    return <LoginPage onSuccess={(u) => setUser(u)} />
  }

  return (
    <div
      data-theme={shellTheme}
      className="pf-app h-screen w-screen overflow-hidden flex flex-col"
    >
      {/* Minimal 44px Studio Top Bar */}
      <TopBar
        user={user}
        projects={projects}
        activeProject={activeProject}
        activePage={activePage}
        byokStatus={byokStatus}
        shellTheme={shellTheme}
        sidebarOpen={sidebarOpen}
        onToggleSidebar={() => setSidebarOpen((o) => !o)}
        onSelectProject={handleSelectProject}
        onSelectPage={(pageId) => {
          if (activeProjectId) handleSelectPage(activeProjectId, pageId)
        }}
        onCreateQuickProject={() => {
          setSidebarOpen(true)
          setCreateFormOpen(true)
        }}
        onOpenImportHtml={() => setImportModalOpen(true)}
        onOpenSfsGenerator={() => setSfsTargets([])}
        onOpenHtmlStudio={() => setHtmlStudioOpen(true)}
        onOpenByokModal={() => setByokModalOpen(true)}
        onOpenPromptModal={() => setPromptModalOpen(true)}
        onToggleTheme={() => setShellTheme((t) => (t === 'dark' ? 'light' : 'dark'))}
        onLogout={handleLogout}
      />

      {/* Main 3-Column Studio Area: Collapsible Sidebar + Canvas + Right Chat */}
      <div className="flex-1 min-h-0 flex overflow-hidden canvas-dot-grid">
        {sidebarOpen && (
          <StudioRailAndNav
            projects={projects}
            activeProject={activeProject}
            activePage={activePage}
            createFormOpen={createFormOpen}
            onSetCreateFormOpen={setCreateFormOpen}
            onSelectProject={handleSelectProject}
            onSelectPage={handleSelectPage}
            onCreateProject={handleCreateProject}
            onRenameProject={handleRenameProject}
            onDeleteProject={handleDeleteProject}
            onCreatePage={handleCreatePage}
            onRenamePage={handleRenamePage}
            onDeletePage={handleDeletePage}
          />
        )}

        <main ref={splitContainerRef} className="flex-1 min-w-0 h-full flex relative overflow-hidden">
          <div style={{ width: `${leftRatio}%` }} className="h-full min-w-0">
            <PreviewCanvas
              key={effectivePageId}
              project={activeProject}
              activePage={activePage}
              versions={versions}
              selectedVersion={selectedVersion}
              previewHtml={previewHtml}
              loadingPreview={loadingPreview}
              isRunning={Boolean(activePage?.is_running ?? activeProject?.is_running)}
              viewport={viewport}
              shellLayout="floating-figma"
              onViewportChange={setViewport}
              onSelectVersion={handleSelectVersion}
              onSetBaseline={handleSetBaseline}
              onQuickPrompt={(p) => setPromptDraft(p)}
              onOpenImportHtml={() => setImportModalOpen(true)}
              onRepairRuntimeError={handleRepairRuntimeError}
              onVisualPatched={async (res) => {
                setProjects((prev) => prev.map((p) => (p.id === res.project.id ? res.project : p)))
                setVersions((prev) => [
                  res.version,
                  ...prev.filter((v) => v.version_num !== res.version.version_num),
                ])
                setSelectedVersion(res.version.version_num)
                const targetPageId = res.page?.id ?? effectivePageId
                if (targetPageId) {
                  await loadVersionPreview(targetPageId, res.version.version_num)
                }
                toast(`已将可视化拖拽微调写回代码，落盘新版本 V${res.version.version_num}`, 'success')
              }}
              onSelectedTargetsChange={setSelectedCanvasTargets}
              onGenerateSfsFromSelection={setSfsTargets}
              deselectTargetSignal={deselectTargetSignal}
            />
          </div>

          {/* Draggable Split Handle */}
          <div
            onMouseDown={() => {
              draggingRef.current = true
              document.body.style.cursor = 'col-resize'
              document.body.style.userSelect = 'none'
            }}
            title="拖拽调整画布与对话栏比例"
            className="w-1.5 shrink-0 transition-colors cursor-col-resize relative group z-10 bg-transparent"
          >
            <div
              className="absolute top-1/2 -translate-y-1/2 left-1/2 -translate-x-1/2 w-0.5 h-10 rounded-full transition"
              style={{ backgroundColor: 'var(--pf-border-strong)' }}
            />
          </div>

          <div style={{ width: `${100 - leftRatio}%` }} className="h-full min-w-0">
            <ChatTracePane
              project={activeProject}
              activePage={activePage}
              projectPages={activeProject?.pages ?? []}
              selectedSourcePageIds={selectedSourcePageIds}
              onToggleSourcePage={handleToggleSourcePage}
              runs={runs}
              selectedVersion={selectedVersion}
              runtimeConfig={runtimeConfig}
              profiles={profiles}
              selectedProfileId={selectedProfileId}
              viewport={viewport}
              shellLayout="floating-figma"
              sseState={sseState}
              promptDraft={promptDraft}
              attachedElements={attachedElements}
              attachedPrivateAssets={attachedPrivateAssets}
              selectedCanvasTargets={selectedCanvasTargets}
              onGenerateSfsFromSelection={setSfsTargets}
              referenceImageUrl={referenceImage?.url ?? null}
              projectDesigns={projectDesigns}
              selectedDesignIds={selectedDesignIds}
              uploadingDesigns={uploadingDesigns}
              onUploadProjectDesigns={handleUploadProjectDesigns}
              onToggleSelectDesign={handleToggleSelectDesign}
              onRenameProjectDesign={handleRenameProjectDesign}
              onDeleteProjectDesign={handleDeleteProjectDesign}
              onPromptDraftChange={setPromptDraft}
              onSelectProfileId={setSelectedProfileId}
              onRemoveAttachedElement={(id) =>
                setAttachedElements((prev) => prev.filter((e) => e.id !== id))
              }
              onRemovePrivateAsset={(cropHash) =>
                setAttachedPrivateAssets((prev) => prev.filter((x) => x.crop_hash !== cropHash))
              }
              onRemoveSelectedTarget={(pfId) => {
                setSelectedCanvasTargets((prev) => prev.filter((x) => x.pf_id !== pfId))
                setDeselectTargetSignal({ pf_id: pfId, seq: Date.now() })
              }}
              onClearSelectedTargets={() => {
                setSelectedCanvasTargets([])
                setDeselectTargetSignal({ pf_id: '__ALL__', seq: Date.now() })
              }}
              onClearReferenceImage={() => setReferenceImage(null)}
              onOpenElementPicker={() => setElementModalMode('pick')}
              onOpenDeconstructModal={() => setDeconstructModalOpen(true)}
              onOpenByokModal={() => setByokModalOpen(true)}
              onSubmitPrompt={handleSubmitPrompt}
              onCancelRun={handleCancelRun}
              onRetryRun={handleRetryRun}
              onExcludeElementAndRetry={handleExcludeElementAndRetry}
              onJumpToVersion={handleSelectVersion}
              onVoiceError={(msg) => toast(msg, 'error')}
            />
          </div>
        </main>
      </div>

      {/* Modals */}
      <ElementLibraryModal
        open={elementModalMode !== null}
        mode={elementModalMode || 'manage'}
        initialSelectedIds={attachedElements.map((e) => e.id)}
        onClose={() => {
          setElementModalMode(null)
          refreshSharedElements()
        }}
        onConfirmPick={(picked) => setAttachedElements(picked)}
        onOpenDeconstruct={() => {
          setElementModalMode(null)
          setDeconstructModalOpen(true)
        }}
        onToast={toast}
      />

      <DesignDeconstructModal
        open={deconstructModalOpen}
        projectId={activeProjectId}
        sharedElements={sharedElements}
        onClose={() => setDeconstructModalOpen(false)}
        onBringToChat={({
          privateAssets,
          sharedElements: linked,
          referenceImageHash,
          referenceImageUrl,
          referenceWidth,
          referenceHeight,
        }) => {
          setAttachedPrivateAssets(privateAssets)
          const mergedSharedMap = new Map(attachedElements.map((x) => [x.id, x]))
          for (const s of linked) mergedSharedMap.set(s.id, s)
          const mergedShared = Array.from(mergedSharedMap.values())
          if (linked.length > 0) {
            setAttachedElements(mergedShared)
          }
          setReferenceImage({ hash: referenceImageHash, url: referenceImageUrl })

          const isEmptyProjectV0 =
            (activePage?.current_version ?? activeProject?.current_version ?? 0) === 0 && versions.length === 0
          if (isEmptyProjectV0 && !(activePage?.is_running ?? activeProject?.is_running)) {
            const aspectVp = computeAspectPreservingViewport(referenceWidth, referenceHeight)
            toast(
              `已自动返回 Demo 工作台，按原稿比例（${aspectVp.width}×${aspectVp.height}）开始 1:1 高保真生成 V1`,
              'success',
            )
            void handleSubmitPrompt(
              loadV0DirectPrompt(),
              mergedShared.map((e) => e.id),
              'create',
              {
                privateAssets,
                referenceImageHash,
                viewportWidth: aspectVp.width,
                viewportHeight: aspectVp.height,
                baseVersion: 0,
                skipAutoMatch: true,
              },
            )
          } else {
            const countText =
              privateAssets.length > 0 || linked.length > 0
                ? `已带入 ${privateAssets.length} 个私有图元${linked.length ? ` + ${linked.length} 个共享图元` : ''}及设计稿至对话`
                : '已带入设计稿原图至对话'
            toast(
              (activePage?.is_running ?? activeProject?.is_running)
                ? `${countText}（当前有任务运行中，结束后即可发送）`
                : `${countText}，可补充交互指令后发起新版本迭代`,
              'success',
            )
          }
        }}
        onSharedElementsUpdated={refreshSharedElements}
        onOpenByokModal={() => setByokModalOpen(true)}
        onToast={toast}
      />

      <ApiKeyModal
        open={byokModalOpen}
        status={byokStatus}
        onClose={() => setByokModalOpen(false)}
        onUpdated={(next) => setByokStatus(next)}
      />

      {sfsTargets && activeProject && (
        <SfsGeneratorModal
          project={activeProject}
          activePage={activePage}
          versions={versions}
          selectedVersion={selectedVersion}
          initialTargets={sfsTargets}
          defaultSkill={byokStatus?.harness?.sfs_skill}
          previewHtml={previewHtml}
          runs={runs}
          onClose={() => setSfsTargets(null)}
        />
      )}

      {htmlStudioOpen && activeProjectId && activePage && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-6">
          <div className="relative flex h-[85vh] w-[92vw] flex-col rounded-lg bg-white text-gray-900 shadow-xl">
            <div className="flex items-center justify-between border-b px-4 py-2 text-sm">
              <span>HTML 原型工作台 · {activePage.name}</span>
              <button className="rounded px-2 py-1" onClick={() => setHtmlStudioOpen(false)}>关闭</button>
            </div>
            <div className="min-h-0 flex-1">
              <HtmlStudioHost pageId={activePage.id} onImported={() => void loadPageState(activeProjectId, activePage.id)} />
            </div>
          </div>
        </div>
      )}

      <PromptConfigModal
        open={promptModalOpen}
        status={byokStatus}
        onClose={() => setPromptModalOpen(false)}
        onUpdated={(next) => setByokStatus(next)}
        onOpenByokModal={() => setByokModalOpen(true)}
      />

      <ImportHtmlModal
        open={importModalOpen}
        project={activeProject}
        activePage={activePage}
        onClose={() => setImportModalOpen(false)}
        onImported={handleImportedHtml}
      />

      {/* Toast Stack */}
      <div className="fixed bottom-5 right-5 z-[60] flex flex-col gap-2 pointer-events-none">
        {toasts.map((t) => (
          <div
            key={t.id}
            className={`px-4 py-2.5 rounded-lg text-xs shadow-lg pointer-events-auto ${
              t.tone === 'success'
                ? 'pf-pill-success'
                : t.tone === 'error'
                  ? 'pf-pill-danger'
                  : 'pf-popover'
            }`}
          >
            {t.message}
          </div>
        ))}
      </div>
    </div>
  )
}
