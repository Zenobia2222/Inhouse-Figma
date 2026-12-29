import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { motion } from 'framer-motion'
import { Loader2 } from 'lucide-react'
import { api, ApiError, subscribeRunStream } from './api'
import { AppModalsHost } from './components/AppModalsHost'
import { AssemblyWorkbench } from './components/assembly/AssemblyWorkbench'
import { ChatTracePane } from './components/ChatTracePane'
import { ExitPresentationBubble } from './components/ExitPresentationBubble'
import { showDesignPool, showLegacySfs } from './documentFeatures'
import { LoginPage } from './components/LoginPage'
import { PreviewCanvas } from './components/PreviewCanvas'
import { StudioRailAndNav } from './components/StudioRailAndNav'
import { TopBar } from './components/TopBar'
import { useAppModals } from './hooks/useAppModals'
import { useReferenceDesigns } from './hooks/useReferenceDesigns'
import { useSplitPane } from './hooks/useSplitPane'
import { useToast } from './hooks/useToast'
import { useWorkspaceMode } from './hooks/useWorkspaceMode'
import { createRequestCounter, mergeProjectPageUpdate, pickDefaultPage } from './utils/pageSession'
import {
  VIEWPORT_PRESETS,
  type AttachedReferenceDesign,
  type CroppedAssetOut,
  type ImportHtmlOut,
  type PageControlItem,
  type Project,
  type ProjectDesign,
  type ProjectVersion,
  type ReferenceDesignInput,
  type RunItem,
  type RuntimeConfig,
  type SelectedCanvasTarget,
  type SharedElement,
  type ShellTheme,
  type UserApiKeyStatus,
  type UserInfo,
  type ViewportSpec,
} from './types'

const LAST_PROJECT_KEY = 'protoforge_last_project_v1'
const LAST_PAGE_KEY = 'protoforge_last_page_v1'

export default function App() {
  const [authChecked, setAuthChecked] = useState(false)
  const [user, setUser] = useState<UserInfo | null>(null)
  const [runtimeConfig, setRuntimeConfig] = useState<RuntimeConfig | null>(null)
  const [byokStatus, setByokStatus] = useState<UserApiKeyStatus | null>(null)
  const [shellTheme, setShellTheme] = useState<ShellTheme>(() => {
    const saved = localStorage.getItem('protoforge_shell_theme_v3') || localStorage.getItem('protoforge_shell_theme_v2')
    if (saved === 'dark' || saved === 'clinical-dark' || saved === 'linear-dark') return 'dark'
    return 'light'
  })
  const [sharedElements, setSharedElements] = useState<SharedElement[]>([])

  const [projects, renderProjects] = useState<Project[]>([])
  // Responses can arrive in one React batch. Gate preview effects on the latest accepted snapshot.
  const projectsRef = useRef<Project[]>([])
  const setProjects = useCallback((update: Project[] | ((prev: Project[]) => Project[])) => {
    const prev = projectsRef.current
    const next = typeof update === 'function' ? update(prev) : update
    if (next === prev) return false
    projectsRef.current = next
    renderProjects(next)
    return true
  }, [])
  const [activeProjectId, setActiveProjectId] = useState<string | null>(null)
  const [activePageId, setActivePageId] = useState<string | null>(null)
  const [selectedSourcePageIds, setSelectedSourcePageIds] = useState<string[]>([])
  const [versions, setVersions] = useState<ProjectVersion[]>([])
  const [selectedVersion, setSelectedVersion] = useState<number | null>(null)
  const [previewHtml, setPreviewHtml] = useState<string>('')
  const [loadingPreview, setLoadingPreview] = useState(false)
  const [runs, setRuns] = useState<RunItem[]>([])

  const [viewport, setViewport] = useState<ViewportSpec>(VIEWPORT_PRESETS[0])

  const readStoredPageViewport = useCallback((pageId: string | null | undefined): ViewportSpec => {
    if (!pageId) return VIEWPORT_PRESETS[0]
    try {
      const raw = localStorage.getItem(`pf_page_viewport:${pageId}`)
      if (raw) {
        const parsed = JSON.parse(raw) as { width?: number; height?: number }
        const w = Math.round(Number(parsed?.width))
        const h = Math.round(Number(parsed?.height))
        if (Number.isFinite(w) && Number.isFinite(h) && w >= 120 && h >= 120 && w <= 7680 && h <= 7680) {
          return { id: 'widescreen', label: `${w}×${h}`, width: w, height: h }
        }
      }
    } catch {
      // ignore storage errors
    }
    return VIEWPORT_PRESETS[0]
  }, [])

  const applyAndPersistPageViewport = useCallback((pageId: string | null | undefined, width: number, height: number) => {
    const w = Math.round(Number(width))
    const h = Math.round(Number(height))
    if (!Number.isFinite(w) || !Number.isFinite(h) || w < 120 || h < 120 || w > 7680 || h > 7680) return
    const next: ViewportSpec = { id: 'widescreen', label: `${w}×${h}`, width: w, height: h }
    setViewport(next)
    if (pageId) {
      try {
        localStorage.setItem(`pf_page_viewport:${pageId}`, JSON.stringify({ width: w, height: h }))
      } catch {
        // ignore storage errors
      }
    }
  }, [])
  const [promptDraft, setPromptDraft] = useState('')
  const [attachedElements, setAttachedElements] = useState<SharedElement[]>([])
  const [attachedPrivateAssets, setAttachedPrivateAssets] = useState<CroppedAssetOut[]>([])
  const [selectedCanvasTargets, setSelectedCanvasTargets] = useState<SelectedCanvasTarget[]>([])
  const [pageControls, setPageControls] = useState<PageControlItem[]>([])
  const [defineFocusedControlId, setDefineFocusedControlId] = useState<string | null>(null)
  const [pickForChatActive, setPickForChatActive] = useState(false)
  const [deselectTargetSignal, setDeselectTargetSignal] = useState<{ pf_id: string; seq: number } | null>(null)
  const [projectDesigns, setProjectDesigns] = useState<ProjectDesign[]>([])
  const [uploadingDesigns, setUploadingDesigns] = useState(false)
  const [sseState, setSseState] = useState<'idle' | 'connected' | 'reconnecting'>('idle')

  const sseUnsubRef = useRef<(() => void) | null>(null)
  const commitOverridesRef = useRef<Map<string, string>>(new Map())
  const [pageRequest] = useState(createRequestCounter)
  const [previewRequest] = useState(createRequestCounter)

  const activeProject = projects.find((p) => p.id === activeProjectId) || null
  const activePage =
    activeProject?.pages?.find((pg) => pg.id === activePageId) || pickDefaultPage(activeProject) || null
  const effectivePageId = activePage?.id ?? null

  const { toasts, pushToast: toast } = useToast()
  const modals = useAppModals()
  const {
    createFormOpen, setCreateFormOpen, setElementModalMode, setDeconstructModalOpen,
    setDeconstructInitialRef, setDesignLibraryUploadFile, setMasterGoModalOpen, setByokModalOpen,
    setPromptModalOpen, shortcutsModalOpen, setShortcutsModalOpen, setImportModalOpen,
    setHtmlStudioOpen, setSfsTargets,
  } = modals
  const workspace = useWorkspaceMode()
  const {
    workspaceMode, lastNonPresentMode, pendingPatchCount, setPendingPatchCount,
    previewCanvasRef, applyWorkspaceMode, handleRequestWorkspaceMode,
  } = workspace

  const handleSafeWorkspaceMode = useCallback(
    (next: 'define' | 'edit' | 'present') => {
      if (activePage?.page_type === 'flow' && next !== 'define') {
        toast('装配工作台仅支持讨论与编排；确认生成组合页后可在新页面中演示', 'info')
        return
      }
      if (activePage?.origin_kind === 'assembly' && next === 'edit') {
        toast('组合页专注跨页交互与演示；如需微调单页视觉，请回到对应源页面修改后刷新快照', 'info')
        return
      }
      handleRequestWorkspaceMode(next)
    },
    [activePage?.page_type, activePage?.origin_kind, handleRequestWorkspaceMode, toast],
  )

  useEffect(() => {
    if (activePage?.page_type === 'flow' && workspaceMode !== 'define') {
      applyWorkspaceMode('define')
    } else if (activePage?.origin_kind === 'assembly' && workspaceMode === 'edit') {
      applyWorkspaceMode('define')
    }
  }, [activePage?.id, activePage?.page_type, activePage?.origin_kind, workspaceMode, applyWorkspaceMode])
  const designs = useReferenceDesigns({
    activeProjectId, activeProject, activePage, effectivePageId, projectDesigns, versions,
    promptDraft, setPromptDraft, setAttachedElements, setAttachedPrivateAssets,
    setSelectedCanvasTargets, setDeselectTargetSignal, applyAndPersistPageViewport, modals, toast,
  })
  const {
    referenceDesigns, setReferenceDesigns, genMode, setGenMode, uploadingTempRefCount,
    setUploadingTempRefCount, pageSession, canAttachDesign, updateSharedSelection,
    activeMasterGoBundle, setActiveMasterGoBundle, recoverableMasterGoBundle, setRecoverableMasterGoBundle,
    bindMasterGoBundle, handleGenModeChange, handleRemoveReferenceDesign, handleUploadTempReference,
    handleSaveTempToLibrary, handleToggleSelectDesign, handleRemovePrivateAsset, handleClearReferenceImage,
  } = designs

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

  const { sidebarOpen, setSidebarOpen, leftRatio, splitContainerRef, startDragging } = useSplitPane()

  useEffect(() => {
    const isTypingTarget = (target: EventTarget | null) => {
      const el = target as HTMLElement | null
      if (!el) return false
      const tag = (el.tagName || '').toLowerCase()
      return tag === 'input' || tag === 'textarea' || tag === 'select' || el.isContentEditable
    }
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.altKey && (e.key === 's' || e.key === 'S')) {
        if (workspaceMode === 'define' && previewHtml) {
          e.preventDefault()
          setPickForChatActive((v) => !v)
        }
        return
      }
      if (e.key === 'Escape') {
        if (pickForChatActive) {
          e.preventDefault()
          setPickForChatActive(false)
          return
        }
        if (workspaceMode === 'present') {
          e.preventDefault()
          applyWorkspaceMode(lastNonPresentMode)
          return
        }
        if (shortcutsModalOpen) {
          e.preventDefault()
          setShortcutsModalOpen(false)
          return
        }
        if (workspaceMode === 'edit') {
          previewCanvasRef.current?.clearSelection()
        }
        return
      }
      if (isTypingTarget(e.target)) return

      if (e.altKey && e.key === '1') {
        e.preventDefault()
        handleSafeWorkspaceMode('define')
      } else if (e.altKey && e.key === '2') {
        e.preventDefault()
        handleSafeWorkspaceMode('edit')
      } else if (e.altKey && e.key === '3') {
        e.preventDefault()
        handleSafeWorkspaceMode('present')
      } else if ((e.ctrlKey || e.metaKey) && !e.shiftKey && (e.key === 'z' || e.key === 'Z')) {
        if (workspaceMode === 'edit' && pendingPatchCount > 0) {
          e.preventDefault()
          previewCanvasRef.current?.undoLastPatch()
        }
      } else if (e.key === '?' || (e.shiftKey && e.code === 'Slash')) {
        e.preventDefault()
        setShortcutsModalOpen((v) => !v)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [
    workspaceMode,
    lastNonPresentMode,
    applyWorkspaceMode,
    handleSafeWorkspaceMode,
    pickForChatActive,
    shortcutsModalOpen,
    pendingPatchCount,
    previewHtml,
    previewCanvasRef,
    setShortcutsModalOpen,
  ])

  useEffect(() => {
    if (workspaceMode !== 'define') {
      setPickForChatActive(false)
      setDefineFocusedControlId(null)
    }
  }, [workspaceMode])

  useEffect(() => {
    setPickForChatActive(false)
    setDefineFocusedControlId(null)
  }, [activeProjectId, activePageId])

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
      const [cfg, byok, prjs, elems] = await Promise.all([
        api.getRuntimeConfig(),
        api.getUserApiKey(),
        api.listProjects(),
        api.listElements(),
      ])
      setRuntimeConfig(cfg)
      setByokStatus(byok)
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
  }, [setSidebarOpen, setProjects])

  useEffect(() => {
    if (user) {
      loadWorkspaceBootstrap()
    }
  }, [user, loadWorkspaceBootstrap])

  // 3. Load preview HTML for selected version (Page-scoped)
  const loadVersionPreview = useCallback(
    async (pageId: string, versionNum: number | null) => {
      const requestId = previewRequest.next()
      setPreviewHtml('')
      setSelectedCanvasTargets([])
      if (!pageId || !versionNum || versionNum <= 0) {
        setLoadingPreview(false)
        return
      }
      setLoadingPreview(true)
      try {
        const html = await api.getPageVersionPreviewHtml(pageId, versionNum)
        if (previewRequest.isCurrent(requestId)) setPreviewHtml(html)
      } catch (err) {
        if (previewRequest.isCurrent(requestId)) toast(err instanceof Error ? err.message : '加载预览失败', 'error')
      } finally {
        if (previewRequest.isCurrent(requestId)) setLoadingPreview(false)
      }
    },
    [previewRequest, toast],
  )

  // 4. Attach SSE stream with `afterSeq` catch-up (Page-scoped)
  const attachToRunStream = useCallback(
    (pageId: string, runId: string, afterSeq: number) => {
      const requestId = pageRequest.current()
      const token = pageSession.current()
      const isCurrent = () => pageSession.isCurrent(token) && pageRequest.isCurrent(requestId)
      sseUnsubRef.current?.()
      setSseState('connected')

      sseUnsubRef.current = subscribeRunStream(runId, afterSeq, {
        onConnectionChange: (st) => {
          if (isCurrent()) setSseState(st)
        },
        onTrace: (ev) => {
          if (!isCurrent()) return
          setRuns((prev) =>
            prev.map((r) => {
              if (r.id !== runId) return r
              if (r.events.some((existing) => existing.seq === ev.seq)) return r
              return { ...r, events: [...r.events, ev].sort((a, b) => a.seq - b.seq) }
            }),
          )
        },
        onDone: async (donePayload) => {
          if (!isCurrent()) return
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
            if (!isCurrent()) return
            const targetPg = freshProjects.flatMap((p) => p.pages).find((pg) => pg.id === pageId)
            if (!targetPg || !setProjects((prev) => mergeProjectPageUpdate(prev, targetPg.project_id, targetPg))) return
            setVersions(
              freshVersions.map((v) => {
                const key = `${pageId}:${v.version_num}`
                if (!commitOverridesRef.current.has(key)) return v
                const localMsg = commitOverridesRef.current.get(key) ?? ''
                if ((v.commit_message || '') === localMsg) {
                  commitOverridesRef.current.delete(key)
                  return v
                }
                return { ...v, commit_message: localMsg }
              }),
            )
            if (donePayload.status === 'success' && donePayload.result_version) {
              if (donePayload.result_version < targetPg.current_version) return
              setRecoverableMasterGoBundle(null)
              setSelectedVersion(donePayload.result_version)
              await loadVersionPreview(pageId, donePayload.result_version)
              if (!isCurrent()) return
              toast(`已生成并落盘新版本 V${donePayload.result_version}`, 'success')
            } else {
              if (targetPg.page_type === 'screen' && targetPg.current_version === 0) {
                api
                  .getLatestPageMasterGoBundle(pageId)
                  .then((latestBundle) => {
                    if (isCurrent() && latestBundle && latestBundle.state === 'READY') {
                      setRecoverableMasterGoBundle(latestBundle)
                    }
                  })
                  .catch(() => {
                    // ignore
                  })
              }
              if (donePayload.status === 'timeout') {
                toast('任务超过硬超时限制，已自动还原上一版', 'error')
              } else if (donePayload.status === 'failed') {
                toast(donePayload.error_message_safe || '生成失败，上一版本已自动保留完好', 'error')
              }
            }
          } catch {
            // ignore secondary refresh error
          }
        },
      })
    },
    [setProjects, pageSession, pageRequest, loadVersionPreview, toast, setRecoverableMasterGoBundle],
  )

  // 5. Load active page state & auto-resume running SSE
  const loadPageState = useCallback(
    async (projectId: string, pageId: string) => {
      const requestId = pageRequest.next()
      sseUnsubRef.current?.()
      sseUnsubRef.current = null
      setSseState('idle')
      localStorage.setItem(LAST_PROJECT_KEY, projectId)
      localStorage.setItem(LAST_PAGE_KEY, pageId)

      setProjectDesigns([])
      setSelectedSourcePageIds([])
      setSelectedCanvasTargets([])
      try {
        const [proj, vers, runList, designList] = await Promise.all([
          api.getProject(projectId),
          api.listPageVersions(pageId),
          api.listPageRuns(pageId),
          showDesignPool ? api.listPageDesigns(pageId).catch(() => []) : [],
        ])
        if (!pageRequest.isCurrent(requestId)) return
        const targetPage = proj.pages.find((pg) => pg.id === pageId)
        if (!targetPage || !setProjects((prev) =>
          mergeProjectPageUpdate(prev, projectId, targetPage, { updatedAt: proj.updated_at }),
        )) return
        setVersions(vers)
        setRuns((prev) =>
          runList.map((serverRun) => {
            const localRun = prev.find((item) => item.id === serverRun.id)
            const localReferences = (localRun?.attached_elements || []).filter(
              (item) => item.source === 'reference_design',
            )
            if (
              localReferences.length === 0 ||
              serverRun.attached_elements.some((item) => item.source === 'reference_design')
            ) {
              return serverRun
            }
            return {
              ...serverRun,
              attached_elements: [...localReferences, ...serverRun.attached_elements],
            }
          }),
        )
        setProjectDesigns(designList)

        const targetVer =
          targetPage.baseline_version > 0
            ? targetPage.baseline_version
            : vers.length > 0
              ? vers[0].version_num
              : null
        setSelectedVersion(targetVer)
        await loadVersionPreview(pageId, targetVer)
        if (!pageRequest.isCurrent(requestId)) return

        const runningRun = runList.find((r) => r.status === 'running')
        if (runningRun) {
          const lastSeq = runningRun.events.reduce((mx, e) => Math.max(mx, e.seq), 0)
          attachToRunStream(pageId, runningRun.id, lastSeq)
        }
      } catch (err) {
        if (pageRequest.isCurrent(requestId)) {
          toast(err instanceof Error ? err.message : '加载页面数据失败', 'error')
        }
      }
    },
    [pageRequest, setProjects, attachToRunStream, loadVersionPreview, toast],
  )

  useLayoutEffect(() => () => {
    pageSession.advance()
    previewRequest.next()
    pageRequest.next()
  }, [activeProjectId, effectivePageId, pageSession, pageRequest, previewRequest])

  useEffect(() => {
    setGenMode('revise')
    setUploadingTempRefCount(0)
    setViewport(readStoredPageViewport(effectivePageId))
    setSfsTargets(null)
    setHtmlStudioOpen(false)
    setImportModalOpen(false)
    setReferenceDesigns([])
    setDeconstructInitialRef(null)
    setDesignLibraryUploadFile(null)
    setAttachedPrivateAssets([])
    setAttachedElements([])
    setVersions([])
    setRuns([])
    setSelectedVersion(null)
    setPreviewHtml('')
    setLoadingPreview(false)
    setSelectedCanvasTargets([])
    setPageControls([])
    setActiveMasterGoBundle(null)
    setRecoverableMasterGoBundle(null)
  }, [
    activeProjectId, effectivePageId, readStoredPageViewport, setGenMode,
    setUploadingTempRefCount, setSfsTargets, setHtmlStudioOpen, setImportModalOpen, setReferenceDesigns,
    setDeconstructInitialRef, setDesignLibraryUploadFile, setActiveMasterGoBundle, setRecoverableMasterGoBundle,
  ])

  const activePageType = activePage?.page_type
  const activePageCurrentVer = activePage?.current_version
  const activePageBaselineVer = activePage?.baseline_version

  useEffect(() => {
    let cancelled = false
    if (
      effectivePageId &&
      activePageType === 'screen' &&
      activePageCurrentVer === 0 &&
      activePageBaselineVer === 0
    ) {
      api
        .getLatestPageMasterGoBundle(effectivePageId)
        .then((bundle) => {
          if (!cancelled && bundle && bundle.state === 'READY') {
            setRecoverableMasterGoBundle(bundle)
          }
        })
        .catch(() => {
          // ignore
        })
    }
    return () => {
      cancelled = true
    }
  }, [effectivePageId, activePageType, activePageCurrentVer, activePageBaselineVer, setRecoverableMasterGoBundle])

  useEffect(() => {
    if (activeProjectId && effectivePageId) {
      if (activePageType === 'flow') {
        setProjectDesigns([])
        return () => {
          pageRequest.next()
          previewRequest.next()
          sseUnsubRef.current?.()
        }
      }
      loadPageState(activeProjectId, effectivePageId)
    } else {
      setProjectDesigns([])
    }
    return () => {
      pageRequest.next()
      previewRequest.next()
      sseUnsubRef.current?.()
    }
  }, [activeProjectId, effectivePageId, activePageType, loadPageState, pageRequest, previewRequest])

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
      setProjects((prev) => prev.map((p) => (p.id === id ? { ...p, name: updated.name } : p)))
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
      setProjects((prev) => prev.map((p) => p.id !== projectId ? p : {
        ...p, pages: [...p.pages, created].sort((a, b) => a.sort_order - b.sort_order),
      }))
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
      setProjects((prev) => mergeProjectPageUpdate(prev, updated.project_id, updated))
      toast('页面已重命名', 'success')
    } catch (err) {
      toast(err instanceof Error ? err.message : '重命名页面失败', 'error')
    }
  }

  const handleDeletePage = async (pageId: string) => {
    try {
      await api.deletePage(pageId)
      setProjects((prev) => prev.map((project) => {
        if (!project.pages.some((page) => page.id === pageId)) return project
        const remaining = { ...project, pages: project.pages.filter((page) => page.id !== pageId) }
        const main = pickDefaultPage(remaining)
        return {
          ...remaining,
          current_version: main?.current_version ?? 0,
          baseline_version: main?.baseline_version ?? 0,
          session_id: main?.session_id ?? null,
          pending_revert_note: main?.pending_revert_note ?? null,
        }
      }))
      setSelectedSourcePageIds((prev) => prev.filter((id) => id !== pageId))
      if (effectivePageId === pageId && activeProjectId) {
        const nextProj = projectsRef.current.find((p) => p.id === activeProjectId) || null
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
    if (versions.length > 0 && !versions.some((item) => item.version_num === v)) {
      toast(`V${v} 已删除`, 'info')
      return
    }
    setSelectedVersion(v)
    if (effectivePageId) {
      loadVersionPreview(effectivePageId, v)
    }
  }

  const handleDeleteVersion = async (versionNum: number) => {
    if (!effectivePageId) return
    const targetPageId = effectivePageId
    const token = pageSession.current()
    try {
      const res = await api.deletePageVersion(targetPageId, versionNum)
      commitOverridesRef.current.delete(`${targetPageId}:${versionNum}`)
      setProjects((prev) =>
        mergeProjectPageUpdate(prev, res.page.project_id, res.page, { monotonicVersion: false }),
      )
      if (!pageSession.isCurrent(token)) return
      setVersions(res.versions)
      if (selectedVersion === versionNum) {
        const nextVer = res.versions[0]?.version_num ?? null
        setSelectedVersion(nextVer)
        if (nextVer !== null) {
          void loadVersionPreview(targetPageId, nextVer)
        } else {
          previewRequest.next()
          setPreviewHtml('')
          setSelectedCanvasTargets([])
          setPageControls([])
        }
      }
      toast(`已删除 V${versionNum}`, 'info')
    } catch (err) {
      toast(err instanceof Error ? err.message : `删除 V${versionNum} 失败`, 'error')
      throw err
    }
  }

  const handleUpdateCommitMessage = async (versionNum: number, commitMessage: string) => {
    const token = pageSession.current()
    const updated = effectivePageId
      ? await api.updatePageVersionCommitMessage(effectivePageId, versionNum, commitMessage)
      : activeProjectId
        ? await api.updateProjectVersionCommitMessage(activeProjectId, versionNum, commitMessage)
        : null
    if (!updated || !pageSession.isCurrent(token)) return
    if (effectivePageId) {
      commitOverridesRef.current.set(`${effectivePageId}:${versionNum}`, updated.commit_message || '')
    }
    setVersions((prev) =>
      prev.map((v) =>
        v.version_num === updated.version_num
          ? {
              ...v,
              commit_message: updated.commit_message ?? '',
              suggested_commit_message: updated.suggested_commit_message ?? v.suggested_commit_message,
            }
          : v,
      ),
    )
    toast(updated.commit_message ? `已保存 V${versionNum} 版本摘要` : `已清空 V${versionNum} 版本摘要`, 'success')
  }

  const handleSetBaseline = async (v: number) => {
    if (!effectivePageId) return
    try {
      const updatedPage = await api.setPageBaseline(effectivePageId, v)
      setProjects((prev) => mergeProjectPageUpdate(prev, updatedPage.project_id, updatedPage))
      toast(`已将 V${v} 设为当前修改基线（保留历史对话上下文）`, 'success')
    } catch (err) {
      toast(err instanceof Error ? err.message : '切换基线失败', 'error')
    }
  }

  const effectiveBaseVer = selectedVersion ?? activePage?.baseline_version ?? 0
  const hasExistingPageVersion = Boolean(activePage ? activePage.current_version > 0 : activeProject && activeProject.current_version > 0)
  const isFullPageBuild = !hasExistingPageVersion || genMode === 'redesign' || effectiveBaseVer === 0

  const markRunStarted = (projectId: string, pageId: string, runId: string, clearRevertNote = false) => {
    setProjects((prev) => {
      const page = prev.find((p) => p.id === projectId)?.pages.find((pg) => pg.id === pageId)
      if (!page) return prev
      return mergeProjectPageUpdate(prev, projectId, {
        ...page, is_running: true, active_run_id: runId,
        ...(clearRevertNote && { pending_revert_note: null }),
      })
    })
  }

  const handleSubmitPrompt = async (
    prompt: string,
    elementIds: string[],
    mode: 'auto' | 'revise' | 'create' | 'redesign' = 'auto',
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
    const token = pageSession.current()
    const projectId = activeProjectId
    const pageId = activePage.id
    try {
      const isFlow = activePage.page_type === 'flow'
      const baseVer = overrides?.baseVersion ?? selectedVersion ?? activePage.baseline_version ?? 0
      const isFullPageBuild = mode === 'create' || mode === 'redesign' || (baseVer === 0 && mode === 'auto')
      const effectivePrivate = overrides?.privateAssets ?? attachedPrivateAssets
      const effectiveRefs: AttachedReferenceDesign[] =
        overrides && 'referenceImageHash' in overrides
          ? (overrides.referenceImageHash
              ? [
                  {
                    key: `override:${overrides.referenceImageHash}`,
                    source: 'temp',
                    image_hash: overrides.referenceImageHash,
                    image_url: `/api/projects/${activeProjectId}/deconstruct/assets/sources/${overrides.referenceImageHash}.png`,
                    name: '设计稿原图',
                    width: 0,
                    height: 0,
                  },
                ]
              : [])
          : referenceDesigns
      const isMasterGo = Boolean(activeMasterGoBundle && !isFlow)
      const usePngCanvas =
        !isFlow && !isMasterGo && isFullPageBuild && Boolean(effectiveRefs.length || effectivePrivate.length)
      const runViewport = isMasterGo
        ? { width: activeMasterGoBundle!.canvas_width, height: activeMasterGoBundle!.canvas_height }
        : usePngCanvas ? VIEWPORT_PRESETS[0] : viewport
      const referenceDesignsPayload: ReferenceDesignInput[] =
        isFlow || isMasterGo
          ? []
          : effectiveRefs.map((rd) => ({
              source: rd.source,
              image_hash: rd.image_hash,
              design_version_id: rd.source === 'library' ? (rd.design_version_id ?? null) : null,
              name: rd.name,
            }))
      const aggregatedPlacements = usePngCanvas
        ? effectiveRefs
            .flatMap((rd) => rd.sharedPlacements || [])
            .filter((item) => elementIds.includes(item.element_id))
        : []
      const hasExplicitAssets =
        isMasterGo || Boolean(overrides?.skipAutoMatch) || elementIds.length > 0 || effectivePrivate.length > 0
      const newRun = await api.createPageRun(pageId, prompt, isMasterGo ? [] : elementIds, {
        mode: isMasterGo ? 'create' : mode,
        viewport_width: runViewport.width,
        viewport_height: runViewport.height,
        base_version: isMasterGo ? 0 : baseVer,
        auto_match_elements: !hasExplicitAssets,
        private_assets: isMasterGo
          ? []
          : effectivePrivate.map((pa) => ({
              crop_hash: pa.crop_hash,
              name: pa.name,
              category: pa.category,
              appearance_desc: pa.appearance_desc,
              effect_desc: pa.effect_desc,
              interaction_desc: pa.interaction_desc,
              base_width: pa.base_width,
              base_height: pa.base_height,
              bbox_rel: pa.bbox_rel,
              element_kind: pa.element_kind,
            })),
        shared_placements: aggregatedPlacements,
        reference_image_hash: isFlow || isMasterGo ? null : (effectiveRefs[0]?.image_hash ?? null),
        reference_designs: referenceDesignsPayload,
        source_page_ids: isFlow ? selectedSourcePageIds : [],
        target_components: isMasterGo ? [] : selectedCanvasTargets,
        mastergo_bundle_id: isMasterGo ? activeMasterGoBundle!.id : null,
      })
      markRunStarted(projectId, pageId, newRun.id, true)
      if (!pageSession.isCurrent(token)) return
      const runForDisplay =
        !isFlow &&
        !isMasterGo &&
        effectiveRefs.length > 0 &&
        !newRun.attached_elements.some((item) => item.source === 'reference_design')
          ? {
              ...newRun,
              attached_elements: [
                ...effectiveRefs.map((rd, idx) => ({
                  element_id: `reference_${rd.image_hash.slice(0, 12)}_${idx + 1}`,
                  source: 'reference_design' as const,
                  name: rd.name || `设计稿 ${idx + 1}`,
                  category: rd.source === 'library' ? '共享设计稿' : '设计稿参考',
                  description: isFullPageBuild ? '首版整页还原参考图' : `迭代融入参考图 ${idx + 1}`,
                  image_hash: rd.image_hash,
                  image_url: rd.image_url,
                  auto_matched: false,
                  design_asset_id: rd.design_asset_id ?? null,
                  design_version_id: rd.design_version_id ?? null,
                  design_version_num: rd.design_version_num ?? null,
                  design_name: rd.name,
                  version_label: rd.version_label ?? null,
                  latest_version_num: rd.latest_version_num ?? null,
                })),
                ...newRun.attached_elements,
              ],
            }
          : newRun
      setPromptDraft('')
      if (usePngCanvas) applyAndPersistPageViewport(activePage.id, runViewport.width, runViewport.height)
      if (isMasterGo) {
        setActiveMasterGoBundle(null)
      }
      if (mode === 'redesign') {
        commitOverridesRef.current.delete(`${activePage.id}:1`)
      }
      setAttachedElements([])
      setAttachedPrivateAssets([])
      setSelectedCanvasTargets([])
      setDeselectTargetSignal({ pf_id: '__ALL__', seq: Date.now() })
      setReferenceDesigns([])
      if (isFlow) setSelectedSourcePageIds([])
      setRuns((prev) => [...prev, runForDisplay])
      attachToRunStream(pageId, newRun.id, 0)
    } catch (err) {
      if (!pageSession.isCurrent(token)) return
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
      const target = projectDesigns.find((d) => d.id === designId)
      await api.deletePageDesign(effectivePageId, designId)
      setProjectDesigns((prev) => prev.filter((d) => d.id !== designId))
      if (target) {
        setReferenceDesigns((current) =>
          current.filter((rd) => !(rd.source === 'temp' && rd.image_hash === target.image_hash)),
        )
      }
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
    const token = pageSession.current()
    const projectId = activeProjectId
    const pageId = effectivePageId
    try {
      const newRun = await api.retryRun(run.id)
      markRunStarted(projectId, pageId, newRun.id)
      if (!pageSession.isCurrent(token)) return
      setRuns((prev) => [...prev, newRun])
      attachToRunStream(pageId, newRun.id, 0)
    } catch (err) {
      if (!pageSession.isCurrent(token)) return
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
    const token = pageSession.current()
    const projectId = activeProjectId
    const pageId = effectivePageId
    try {
      const newRun = await api.retryRun(runId, [elementId])
      markRunStarted(projectId, pageId, newRun.id)
      if (!pageSession.isCurrent(token)) return
      setRuns((prev) => [...prev, newRun])
      toast('已剔除该图元，正在基于原基线重新生成...', 'info')
      attachToRunStream(pageId, newRun.id, 0)
    } catch (err) {
      if (!pageSession.isCurrent(token)) return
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

  const [importToken, setImportToken] = useState<symbol | null>(null)
  const openImportHtml = () => {
    if (activePage?.page_type === 'flow' || activePage?.origin_kind === 'assembly') {
      toast('组合页与装配工作台不支持直接导入 HTML 覆盖，请在源页面导入后刷新快照', 'info')
      return
    }
    setImportToken(pageSession.current())
    setImportModalOpen(true)
  }

  const applySavedVersion = async (res: ImportHtmlOut, token: symbol | null, source: 'import' | 'patch') => {
    const pageId = res.version.page_id ?? effectivePageId
    const page = res.page ?? res.project.pages.find((pg) => pg.id === pageId)
    if (!page || page.id !== pageId || page.id !== effectivePageId || res.project.id !== activeProjectId) return
    const accepted = setProjects((prev) =>
      mergeProjectPageUpdate(prev, res.project.id, page, { updatedAt: res.project.updated_at }),
    )
    if (!accepted || !token || !pageSession.isCurrent(token) || page.current_version !== res.version.version_num) return

    if (source === 'import') setImportModalOpen(false)
    setVersions((prev) => [res.version, ...prev.filter((v) => v.version_num !== res.version.version_num)])
    setSelectedVersion(res.version.version_num)
    if (effectivePageId) await loadVersionPreview(effectivePageId, res.version.version_num)
    const latest = projectsRef.current.find((p) => p.id === activeProjectId)?.pages.find((pg) => pg.id === page.id)
    if (!pageSession.isCurrent(token) || latest?.current_version !== page.current_version) return
    toast(
      source === 'import'
        ? `已导入为 V${res.version.version_num}，可直接预览并继续 AI 迭代`
        : `已将可视化拖拽微调写回代码，落盘新版本 V${res.version.version_num}`,
      'success',
    )
  }

  const handleImportedHtml = (res: ImportHtmlOut) => applySavedVersion(res, importToken, 'import')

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

  const isPresentMode = workspaceMode === 'present'
  const showRightChat = workspaceMode === 'define'

  return (
    <div
      data-theme={shellTheme}
      className="pf-app h-screen w-screen overflow-hidden flex flex-col"
    >
      {isPresentMode && (
        <>
          <ExitPresentationBubble onExit={() => applyWorkspaceMode(lastNonPresentMode)} />
          <motion.div
            role="status"
            initial={{ opacity: 0 }}
            animate={{ opacity: [0, 1, 1, 0] }}
            transition={{ duration: 2, times: [0, 0.1, 0.8, 1] }}
            className="pointer-events-none fixed bottom-8 left-1/2 z-40 -translate-x-1/2 whitespace-nowrap rounded-full bg-slate-900/90 px-4 py-2 text-sm text-white shadow-lg"
          >
            按 <kbd className="rounded border border-white/40 px-1.5">Esc</kbd> 退出演示模式
          </motion.div>
        </>
      )}

      {/* Minimal 44px Studio Top Bar (hidden in Present mode) */}
      {!isPresentMode && (
        <TopBar
          user={user}
          projects={projects}
          activeProject={activeProject}
          activePage={activePage}
          byokStatus={byokStatus}
          shellTheme={shellTheme}
          sidebarOpen={sidebarOpen}
          workspaceMode={workspaceMode}
          pendingPatchCount={pendingPatchCount}
          onChangeWorkspaceMode={handleSafeWorkspaceMode}
          onToggleSidebar={() => setSidebarOpen((o) => !o)}
          onSelectProject={handleSelectProject}
          onSelectPage={(pageId) => {
            if (activeProjectId) handleSelectPage(activeProjectId, pageId)
          }}
          onCreateQuickProject={() => {
            setSidebarOpen(true)
            setCreateFormOpen(true)
          }}
          onOpenDesignLibrary={() => {
            modals.openDesignLibrary('manage')
          }}
          onOpenImportHtml={openImportHtml}
          onOpenSfsGenerator={() => setSfsTargets([])}
          onOpenHtmlStudio={() => setHtmlStudioOpen(true)}
          onOpenByokModal={() => setByokModalOpen(true)}
          onOpenPromptModal={() => setPromptModalOpen(true)}
          onOpenShortcutsModal={() => setShortcutsModalOpen((v) => !v)}
          onToggleTheme={() => setShellTheme((t) => (t === 'dark' ? 'light' : 'dark'))}
          onLogout={handleLogout}
        />
      )}

      {/* Main Studio Area: Define (3 cols) / Edit (left + canvas) / Present (pure 1920x1200 canvas) */}
      <div className="flex-1 min-h-0 flex overflow-hidden canvas-dot-grid">
        {!isPresentMode && sidebarOpen && (
          <StudioRailAndNav
            projects={projects}
            activeProject={activeProject}
            activePage={activePage}
            workspaceMode={workspaceMode}
            pageControls={pageControls}
            onExportRequirements={activePage && selectedVersion && pageControls.length
              ? () => setSfsTargets(selectedCanvasTargets) : undefined}
            selectedControlId={
              workspaceMode === 'edit'
                ? (selectedCanvasTargets.length === 1 ? selectedCanvasTargets[0].pf_id : null)
                : defineFocusedControlId
            }
            referencedControlIds={selectedCanvasTargets.map((t) => t.pf_id)}
            onFocusControl={(pfId) => previewCanvasRef.current?.focusControl(pfId)}
            onPingControl={(pfId) => {
              setDefineFocusedControlId(pfId)
              previewCanvasRef.current?.pingControl(pfId)
            }}
            onToggleReferenceControl={(ctrl) => {
              setSelectedCanvasTargets((prev) => {
                if (prev.some((t) => t.pf_id === ctrl.pf_id)) {
                  return prev.filter((t) => t.pf_id !== ctrl.pf_id)
                }
                return [
                  ...prev,
                  {
                    pf_id: ctrl.pf_id,
                    component_name: ctrl.label,
                    tag: ctrl.role === 'button' ? 'button' : 'input',
                    role: ctrl.role,
                    width: 0,
                    height: 0,
                    x: 0,
                    y: 0,
                    text_preview: ctrl.label,
                    outer_html: ctrl.outer_html,
                    data_action: ctrl.data_action,
                  },
                ]
              })
            }}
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
          {activeProject && activePage?.page_type === 'flow' ? (
            <AssemblyWorkbench
              key={activeProject.id}
              project={activeProject}
              viewport={viewport}
              leftRatio={leftRatio}
              onStartResizeSplit={startDragging}
              onToast={toast}
              onOpenPage={(pageId) => setActivePageId(pageId)}
              onConfirmedNewPage={async (res) => {
                try {
                  const freshProj = await api.getProject(activeProject.id)
                  setProjects((prev) => prev.map((p) => (p.id === freshProj.id ? freshProj : p)))
                } catch {
                  // fallback: still switch active page if refresh fails momentarily
                }
                setActivePageId(res.page_id)
              }}
            />
          ) : (
            <>
              <div style={showRightChat ? { width: `${leftRatio}%` } : undefined} className={`h-full min-w-0 ${showRightChat ? '' : 'flex-1 w-full'}`}>
                <PreviewCanvas
                  ref={previewCanvasRef}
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
                  workspaceMode={workspaceMode}
                  onPendingPatchCountChange={setPendingPatchCount}
                  onSelectVersion={handleSelectVersion}
                  onUpdateCommitMessage={handleUpdateCommitMessage}
                  onDeleteVersion={handleDeleteVersion}
                  onSetBaseline={handleSetBaseline}
                  onOpenDeconstructModal={() => setDeconstructModalOpen(true)}
                  onOpenImportHtml={openImportHtml}
                  onOpenMasterGoModal={() => setMasterGoModalOpen(true)}
                  designAttachBlocked={!canAttachDesign}
                  onOpenDesignLibrary={() => {
                    if (!canAttachDesign) {
                      toast('当前已绑定 MasterGo 快照或为联调页，暂不支持挂载设计稿', 'error')
                      return
                    }
                    modals.openDesignLibrary('pick')
                  }}
                  onRepairRuntimeError={handleRepairRuntimeError}
                  pageSession={pageSession}
                  onVisualPatched={(res, token) => applySavedVersion(res, token, 'patch')}
                  onSelectedTargetsChange={setSelectedCanvasTargets}
                  onPageControlsChange={setPageControls}
                  onDefineFocusControl={setDefineFocusedControlId}
                  onGenerateSfsFromSelection={showLegacySfs ? setSfsTargets : undefined}
                  deselectTargetSignal={deselectTargetSignal}
                  pickForChatActive={pickForChatActive}
                  onPickElementForChat={(target, shiftKey) => {
                    setSelectedCanvasTargets((prev) =>
                      prev.some((t) => t.pf_id === target.pf_id) ? prev : [...prev, target],
                    )
                    if (!shiftKey) {
                      setPickForChatActive(false)
                    }
                  }}
                  onCancelPickForChat={() => setPickForChatActive(false)}
                  onTogglePickForChat={() => {
                    if (workspaceMode === 'define' && previewHtml) {
                      setPickForChatActive((v) => !v)
                    }
                  }}
                  onIframeHotkey={(action) => {
                    if (action === 'mode_1') handleSafeWorkspaceMode('define')
                    else if (action === 'mode_2') handleSafeWorkspaceMode('edit')
                    else if (action === 'mode_3') handleSafeWorkspaceMode('present')
                    else if (action === 'shortcuts') setShortcutsModalOpen((v) => !v)
                    else if (action === 'escape') {
                      if (pickForChatActive) setPickForChatActive(false)
                      else if (workspaceMode === 'present') applyWorkspaceMode(lastNonPresentMode)
                      else if (shortcutsModalOpen) setShortcutsModalOpen(false)
                      else if (workspaceMode === 'edit') previewCanvasRef.current?.clearSelection()
                    }
                  }}
                />
              </div>

              {showRightChat && (
                <>
                  {/* Draggable Split Handle */}
                  <div
                    onMouseDown={startDragging}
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
                      versions={versions}
                      selectedVersion={selectedVersion}
                      runtimeConfig={runtimeConfig}
                      viewport={viewport}
                      shellLayout="floating-figma"
                      sseState={sseState}
                      promptDraft={promptDraft}
                      attachedElements={attachedElements}
                      placementCounts={referenceDesigns.reduce((counts, rd) => {
                        for (const item of rd.sharedPlacements || []) {
                          counts.set(item.element_id, (counts.get(item.element_id) ?? 0) + 1)
                        }
                        return counts
                      }, new Map<string, number>())}
                      attachedPrivateAssets={attachedPrivateAssets}
                      selectedCanvasTargets={selectedCanvasTargets}
                      onGenerateSfsFromSelection={showLegacySfs ? setSfsTargets : undefined}
                      referenceDesigns={referenceDesigns}
                      genMode={genMode}
                      onGenModeChange={handleGenModeChange}
                      isFullPageBuild={isFullPageBuild}
                      uploadingTempRefCount={uploadingTempRefCount}
                      onRemoveReferenceDesign={handleRemoveReferenceDesign}
                      onOpenDesignLibraryPick={() => {
                        modals.openDesignLibrary('pick')
                      }}
                      onUploadTempReference={handleUploadTempReference}
                      onSaveTempToLibrary={handleSaveTempToLibrary}
                      referenceImageUrl={referenceDesigns[0]?.image_url ?? null}
                      projectDesigns={projectDesigns}
                      selectedDesignId={projectDesigns.find((d) => referenceDesigns.some((rd) => rd.image_hash === d.image_hash))?.id}
                      uploadingDesigns={uploadingDesigns}
                      onUploadProjectDesigns={showDesignPool ? handleUploadProjectDesigns : undefined}
                      onToggleSelectDesign={handleToggleSelectDesign}
                      onRenameProjectDesign={handleRenameProjectDesign}
                      onDeleteProjectDesign={handleDeleteProjectDesign}
                      onPromptDraftChange={setPromptDraft}
                      onRemoveAttachedElement={(id) =>
                        updateSharedSelection(attachedElements.filter(item => item.id !== id))
                      }
                      onRemovePrivateAsset={handleRemovePrivateAsset}
                      onRemoveSelectedTarget={(pfId) => {
                        setSelectedCanvasTargets((prev) => prev.filter((x) => x.pf_id !== pfId))
                        setDeselectTargetSignal({ pf_id: pfId, seq: Date.now() })
                      }}
                      onClearSelectedTargets={() => {
                        setSelectedCanvasTargets([])
                        setDeselectTargetSignal({ pf_id: '__ALL__', seq: Date.now() })
                      }}
                      onClearReferenceImage={handleClearReferenceImage}
                      onOpenElementPicker={() => setElementModalMode('pick')}
                      onOpenDeconstructModal={() => setDeconstructModalOpen(true)}
                      onOpenByokModal={() => setByokModalOpen(true)}
                      onSubmitPrompt={handleSubmitPrompt}
                      onCancelRun={handleCancelRun}
                      onRetryRun={handleRetryRun}
                      onExcludeElementAndRetry={handleExcludeElementAndRetry}
                      onJumpToVersion={handleSelectVersion}
                      onVoiceError={(msg) => toast(msg, 'error')}
                      pickForChatActive={pickForChatActive}
                      onTogglePickForChat={() => setPickForChatActive((v) => !v)}
                      activeMasterGoBundle={activeMasterGoBundle}
                      recoverableMasterGoBundle={recoverableMasterGoBundle}
                      onClearMasterGoBundle={() => setActiveMasterGoBundle(null)}
                      onRecoverMasterGoBundle={(bundle) => {
                        if (!bindMasterGoBundle(bundle)) return
                        if (!promptDraft.trim() && bundle.prefill_prompt) {
                          setPromptDraft(bundle.prefill_prompt)
                        }
                        toast(`已恢复 MasterGo 快照「${bundle.frame_name || bundle.layer_id}」`, 'success')
                      }}
                    />
                  </div>
                </>
              )}
            </>
          )}
        </main>
      </div>

      <AppModalsHost
        modals={modals}
        workspace={workspace}
        designs={designs}
        toasts={toasts}
        toast={toast}
        activeProject={activeProject}
        activeProjectId={activeProjectId}
        activePage={activePage}
        effectivePageId={effectivePageId}
        attachedElements={attachedElements}
        sharedElements={sharedElements}
        refreshSharedElements={refreshSharedElements}
        setPromptDraft={setPromptDraft}
        byokStatus={byokStatus}
        setByokStatus={setByokStatus}
        versions={versions}
        selectedVersion={selectedVersion}
        pageControls={pageControls}
        previewHtml={previewHtml}
        loadPageState={loadPageState}
        handleImportedHtml={handleImportedHtml}
      />
    </div>
  )
}
