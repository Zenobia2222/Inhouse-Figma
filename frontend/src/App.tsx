import React, { useCallback, useEffect, useRef, useState } from 'react'
import { motion } from 'framer-motion'
import { GripVertical, Loader2, X } from 'lucide-react'
import { api, ApiError, subscribeRunStream } from './api'
import { ApiKeyModal } from './components/ApiKeyModal'
import { ChatTracePane } from './components/ChatTracePane'
import { DesignDeconstructModal } from './components/DesignDeconstructModal'
import { DesignLibraryModal, type PickedLibraryDesign } from './components/DesignLibraryModal'
import { ElementLibraryModal } from './components/ElementLibraryModal'
import { ImportHtmlModal } from './components/ImportHtmlModal'
import { MasterGoImportModal } from './components/MasterGoImportModal'
import { SfsGeneratorModal } from './components/SfsGeneratorModal'
import { showDesignPool, showLegacySfs } from './documentFeatures'
import { HtmlStudioHost } from './components/HtmlStudioHost'
import { LoginPage } from './components/LoginPage'
import { PreviewCanvas, type PreviewCanvasHandle } from './components/PreviewCanvas'
import { loadV0DirectPrompt, PromptConfigModal } from './components/PromptConfigModal'
import { StudioRailAndNav } from './components/StudioRailAndNav'
import { TopBar } from './components/TopBar'
import {
  VIEWPORT_PRESETS,
  type AttachedReferenceDesign,
  type CroppedAssetOut,
  type ImportHtmlOut,
  type MasterGoBundleOut,
  type PageControlItem,
  type Project,
  type ProjectDesign,
  type ProjectPage,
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
  type WorkspaceMode,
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

function ExitPresentationBubble({ onExit }: { onExit: () => void }) {
  const [position, setPosition] = useState({ left: '100vw', top: '16px' })
  const drag = useRef({ startX: 0, startY: 0, left: 0, top: 0, moved: false })

  return (
    <button
      type="button"
      aria-keyshortcuts="Escape"
      title="点击退出演示（Esc），拖动可移动"
      className="fixed z-50 flex h-11 w-28 touch-none select-none items-center justify-center gap-1.5 rounded-full border border-white/25 bg-slate-900/90 text-sm font-medium text-white shadow-lg cursor-grab active:cursor-grabbing hover:bg-slate-900 focus-visible:ring-2 focus-visible:ring-blue-500"
      style={{
        left: `clamp(0.5rem, ${position.left}, 100vw - 7.5rem)`,
        top: `clamp(0.5rem, ${position.top}, 100dvh - 3.25rem)`,
      }}
      onPointerDown={event => {
        if (!event.isPrimary || event.button !== 0) return
        const { left, top } = event.currentTarget.getBoundingClientRect()
        drag.current = { startX: event.clientX, startY: event.clientY, left, top, moved: false }
        event.currentTarget.setPointerCapture(event.pointerId)
      }}
      onPointerMove={event => {
        if (!event.isPrimary || !event.currentTarget.hasPointerCapture(event.pointerId)) return
        const state = drag.current
        const deltaX = event.clientX - state.startX
        const deltaY = event.clientY - state.startY
        if (!state.moved && Math.hypot(deltaX, deltaY) < 5) return
        state.moved = true
        setPosition({ left: `${state.left + deltaX}px`, top: `${state.top + deltaY}px` })
      }}
      onPointerUp={event => {
        if (!event.isPrimary || !event.currentTarget.hasPointerCapture(event.pointerId)) return
        const { startX, startY, moved } = drag.current
        if (!moved && Math.hypot(event.clientX - startX, event.clientY - startY) < 5) onExit()
      }}
      onClick={event => {
        if (event.detail === 0) onExit()
      }}
    >
      <GripVertical className="size-4 text-slate-300" />
      退出演示
    </button>
  )
}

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
  const [workspaceMode, setWorkspaceMode] = useState<WorkspaceMode>('define')
  const [lastNonPresentMode, setLastNonPresentMode] = useState<'define' | 'edit'>('define')
  const [pendingPatchCount, setPendingPatchCount] = useState(0)
  const [pendingModeSwitch, setPendingModeSwitch] = useState<WorkspaceMode | null>(null)
  const [savingModeSwitch, setSavingModeSwitch] = useState(false)
  const previewCanvasRef = useRef<PreviewCanvasHandle | null>(null)
  const [promptDraft, setPromptDraft] = useState('')
  const [attachedElements, setAttachedElements] = useState<SharedElement[]>([])
  const [attachedPrivateAssets, setAttachedPrivateAssets] = useState<CroppedAssetOut[]>([])
  const [selectedCanvasTargets, setSelectedCanvasTargets] = useState<SelectedCanvasTarget[]>([])
  const [pageControls, setPageControls] = useState<PageControlItem[]>([])
  const [defineFocusedControlId, setDefineFocusedControlId] = useState<string | null>(null)
  const [pickForChatActive, setPickForChatActive] = useState(false)
  const [deselectTargetSignal, setDeselectTargetSignal] = useState<{ pf_id: string; seq: number } | null>(null)
  const [referenceDesigns, setReferenceDesigns] = useState<AttachedReferenceDesign[]>([])
  const [genMode, setGenMode] = useState<'revise' | 'redesign'>('revise')
  const [uploadingTempRefCount, setUploadingTempRefCount] = useState(0)
  const pageSessionRef = useRef(0)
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
  const [projectDesigns, setProjectDesigns] = useState<ProjectDesign[]>([])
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
  const [designLibraryOpen, setDesignLibraryOpen] = useState(false)
  const [designLibraryMode, setDesignLibraryMode] = useState<'manage' | 'pick' | 'deconstruct_pick'>('manage')
  const [designLibraryUploadFile, setDesignLibraryUploadFile] = useState<File | null>(null)
  const [deconstructInitialRef, setDeconstructInitialRef] = useState<{
    source_hash: string
    image_url: string
    width: number
    height: number
    name: string
    design_asset_id: string
    design_version_id: string
    design_version_num: number
    version_label?: string
  } | null>(null)
  const [masterGoModalOpen, setMasterGoModalOpen] = useState(false)
  const [activeMasterGoBundle, setActiveMasterGoBundle] = useState<MasterGoBundleOut | null>(null)
  const [recoverableMasterGoBundle, setRecoverableMasterGoBundle] = useState<MasterGoBundleOut | null>(null)
  const [byokModalOpen, setByokModalOpen] = useState(false)
  const [byokFocusSection, setByokFocusSection] = useState<'mastergo' | null>(null)
  const [promptModalOpen, setPromptModalOpen] = useState(false)
  const [shortcutsModalOpen, setShortcutsModalOpen] = useState(false)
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
  const commitOverridesRef = useRef<Map<string, string>>(new Map())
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

  const applyWorkspaceMode = useCallback((next: WorkspaceMode) => {
    if (next !== 'present') {
      setLastNonPresentMode(next)
    }
    setWorkspaceMode(next)
  }, [])

  const handleRequestWorkspaceMode = useCallback(
    (next: WorkspaceMode) => {
      if (next === workspaceMode) return
      if (workspaceMode === 'edit' && pendingPatchCount > 0) {
        setPendingModeSwitch(next)
        return
      }
      applyWorkspaceMode(next)
    },
    [workspaceMode, pendingPatchCount, applyWorkspaceMode],
  )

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
        handleRequestWorkspaceMode('define')
      } else if (e.altKey && e.key === '2') {
        e.preventDefault()
        handleRequestWorkspaceMode('edit')
      } else if (e.altKey && e.key === '3') {
        e.preventDefault()
        handleRequestWorkspaceMode('present')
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
    handleRequestWorkspaceMode,
    pickForChatActive,
    shortcutsModalOpen,
    pendingPatchCount,
    previewHtml,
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
              setRecoverableMasterGoBundle(null)
              setSelectedVersion(donePayload.result_version)
              await loadVersionPreview(pageId, donePayload.result_version)
              toast(`已生成并落盘新版本 V${donePayload.result_version}`, 'success')
            } else {
              const targetPg = freshProjects
                .flatMap((p) => p.pages || [])
                .find((pg) => pg.id === pageId)
              if (targetPg && targetPg.page_type === 'screen' && targetPg.current_version === 0) {
                api
                  .getLatestPageMasterGoBundle(pageId)
                  .then((latestBundle) => {
                    if (latestBundle && latestBundle.state === 'READY') {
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
      setSelectedSourcePageIds([])
      setSelectedCanvasTargets([])
      try {
        const [proj, vers, runList, designList] = await Promise.all([
          api.getProject(projectId),
          api.listPageVersions(pageId),
          api.listPageRuns(pageId),
          showDesignPool ? api.listPageDesigns(pageId).catch(() => []) : [],
        ])
        if (requestId !== pageRequest.current) return
        setProjects((prev) => prev.map((p) => (p.id === proj.id ? proj : p)))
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
    pageSessionRef.current += 1
    setGenMode('revise')
    setUploadingTempRefCount(0)
    setViewport(readStoredPageViewport(effectivePageId))
    setSfsTargets(null)
    setHtmlStudioOpen(false)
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
    setActiveMasterGoBundle(null)
    setRecoverableMasterGoBundle(null)
  }, [activeProjectId, effectivePageId])

  useEffect(() => {
    let cancelled = false
    if (
      activePage &&
      activePage.page_type === 'screen' &&
      activePage.current_version === 0 &&
      activePage.baseline_version === 0
    ) {
      api
        .getLatestPageMasterGoBundle(activePage.id)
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
  }, [activePage?.id, activePage?.page_type, activePage?.current_version, activePage?.baseline_version])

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

  const handleUpdateCommitMessage = async (versionNum: number, commitMessage: string) => {
    const updated = effectivePageId
      ? await api.updatePageVersionCommitMessage(effectivePageId, versionNum, commitMessage)
      : activeProjectId
        ? await api.updateProjectVersionCommitMessage(activeProjectId, versionNum, commitMessage)
        : null
    if (!updated) return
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

  const effectiveBaseVer = selectedVersion ?? activePage?.baseline_version ?? 0
  const hasExistingPageVersion = Boolean(activePage ? activePage.current_version > 0 : activeProject && activeProject.current_version > 0)
  const isFullPageBuild = !hasExistingPageVersion || genMode === 'redesign' || effectiveBaseVer === 0
  const maxReferences = isFullPageBuild ? 1 : 3
  const canAttachDesign = Boolean(activePage && activePage.page_type !== 'flow' && !activeMasterGoBundle)
  const canAttachDesignRef = useRef(canAttachDesign)
  canAttachDesignRef.current = canAttachDesign
  const maxReferencesRef = useRef(maxReferences)
  maxReferencesRef.current = maxReferences

  const handleGenModeChange = (nextMode: 'revise' | 'redesign') => {
    if (nextMode === 'redesign' && referenceDesignsRef.current.length > 1) {
      if (!window.confirm('切换到「从零重构并替换 V1」仅支持 1 张设计稿，确定仅保留第 1 张并移除其余参考图吗？')) {
        return
      }
      const [first, ...rest] = referenceDesignsRef.current
      for (const rd of rest) {
        if ((rd.privateAssets?.length || 0) > 0 || (rd.sharedElements?.length || 0) > 0) {
          removeReferenceDesignCascade(rd, [first])
        }
      }
      setReferenceDesigns([first])
    }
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
    pageSessionRef.current += 1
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
    const limit = maxReferencesRef.current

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

    if (limit === 1) {
      const nextOne = filtered[0]
      if (current.length >= 1) {
        if (
          !window.confirm(
            genMode === 'redesign'
              ? '当前为「从零重构并替换 V1」（仅支持 1 张设计稿），确定替换为新设计稿吗？'
              : '当前页面为空页（首版整页还原仅支持 1 张设计稿），确定替换为新设计稿吗？',
          )
        ) {
          return false
        }
        for (const old of current) {
          if ((old.privateAssets?.length || 0) > 0 || (old.sharedElements?.length || 0) > 0) {
            removeReferenceDesignCascade(old, [])
          }
        }
      }
      referenceDesignsRef.current = [nextOne]
      setReferenceDesigns([nextOne])
      return true
    }

    const available = limit - current.length
    if (available <= 0) {
      toast(`单次迭代最多支持挂载 ${limit} 张参考设计稿，请先移除已有设计稿`, 'error')
      return false
    }
    const toAppend = filtered.slice(0, available)
    if (filtered.length > available) {
      toast(`单次迭代最多 ${limit} 张，已按顺序挂载前 ${toAppend.length} 张`, 'info')
    }
    const merged = [...current, ...toAppend]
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
    const limit = maxReferencesRef.current
    if (limit > 1 && referenceDesignsRef.current.length >= limit) {
      toast(`单次迭代最多支持挂载 ${limit} 张参考设计稿，请先移除已有设计稿`, 'error')
      return
    }
    const sessionAtStart = pageSessionRef.current
    setUploadingTempRefCount((c) => c + 1)
    try {
      const uploaded = await api.uploadTempReference(activeProjectId, file)
      // H5 guard: drop stale response if page switched or MasterGo was bound mid-upload
      if (pageSessionRef.current !== sessionAtStart || !canAttachDesignRef.current) {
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
      if (pageSessionRef.current === sessionAtStart) {
        toast(err instanceof Error ? err.message : '上传参考设计稿失败', 'error')
      }
    } finally {
      setUploadingTempRefCount((c) => Math.max(0, c - 1))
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
      setDesignLibraryUploadFile(file)
      setDesignLibraryMode('manage')
      setDesignLibraryOpen(true)
    } catch (err) {
      toast(err instanceof Error ? err.message : '准备存入设计稿库失败', 'error')
    }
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
      if (!isFlow && !activeMasterGoBundle && isFullPageBuild && effectiveRefs.length > 1) {
        toast(
          mode === 'redesign'
            ? '整页重设计最多支持 1 张参考设计稿，请先移除多余参考图后再试'
            : '首版整页还原最多支持 1 张参考设计稿，请先移除多余参考图后再试',
          'error',
        )
        return
      }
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
      const newRun = await api.createPageRun(activePage.id, prompt, isMasterGo ? [] : elementIds, {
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
          onChangeWorkspaceMode={handleRequestWorkspaceMode}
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
            setDesignLibraryUploadFile(null)
            setDesignLibraryMode('manage')
            setDesignLibraryOpen(true)
          }}
          onOpenImportHtml={() => setImportModalOpen(true)}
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
              onSetBaseline={handleSetBaseline}
              onOpenDeconstructModal={() => setDeconstructModalOpen(true)}
              onOpenImportHtml={() => setImportModalOpen(true)}
              onOpenMasterGoModal={() => setMasterGoModalOpen(true)}
              designAttachBlocked={!canAttachDesign}
              onOpenDesignLibrary={() => {
                if (!canAttachDesign) {
                  toast('当前已绑定 MasterGo 快照或为联调页，暂不支持挂载设计稿', 'error')
                  return
                }
                setDesignLibraryUploadFile(null)
                setDesignLibraryMode('pick')
                setDesignLibraryOpen(true)
              }}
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
                if (action === 'mode_1') handleRequestWorkspaceMode('define')
                else if (action === 'mode_2') handleRequestWorkspaceMode('edit')
                else if (action === 'mode_3') handleRequestWorkspaceMode('present')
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
                  maxReferences={maxReferences}
                  isFullPageBuild={isFullPageBuild}
                  uploadingTempRefCount={uploadingTempRefCount}
                  onRemoveReferenceDesign={handleRemoveReferenceDesign}
                  onOpenDesignLibraryPick={() => {
                    setDesignLibraryUploadFile(null)
                    setDesignLibraryMode('pick')
                    setDesignLibraryOpen(true)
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
                  onRemovePrivateAsset={(cropHash) => {
                    setAttachedPrivateAssets((prev) => prev.filter((x) => x.crop_hash !== cropHash))
                    setReferenceDesigns((prev) =>
                      prev.map((rd) => ({
                        ...rd,
                        privateAssets: (rd.privateAssets || []).filter((pa) => pa.crop_hash !== cropHash),
                      })),
                    )
                  }}
                  onRemoveSelectedTarget={(pfId) => {
                    setSelectedCanvasTargets((prev) => prev.filter((x) => x.pf_id !== pfId))
                    setDeselectTargetSignal({ pf_id: pfId, seq: Date.now() })
                  }}
                  onClearSelectedTargets={() => {
                    setSelectedCanvasTargets([])
                    setDeselectTargetSignal({ pf_id: '__ALL__', seq: Date.now() })
                  }}
                  onClearReferenceImage={() => {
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
                  }}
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
        </main>
      </div>

      {/* Unsaved visual-edit patches confirmation when leaving Edit mode */}
      {pendingModeSwitch && (
        <div className="fixed inset-0 z-50 bg-black/50 backdrop-blur-xs flex items-center justify-center p-4">
          <div
            className="pf-panel w-full max-w-sm rounded-xl border p-4 space-y-3 shadow-2xl"
            style={{ borderColor: 'var(--pf-border-strong)' }}
          >
            <h3 className="text-sm font-semibold" style={{ color: 'var(--pf-text)' }}>
              当前有 {pendingPatchCount} 项未保存的画布微调
            </h3>
            <p className="text-xs leading-relaxed" style={{ color: 'var(--pf-text-muted)' }}>
              切换模式前请选择将微调保存为新版本，或放弃当前未保存的拖拽修改。
            </p>
            <div className="flex items-center justify-end gap-2 pt-1">
              <button
                type="button"
                disabled={savingModeSwitch}
                onClick={() => setPendingModeSwitch(null)}
                className="pf-btn-ghost px-2.5 py-1.5 text-xs cursor-pointer disabled:opacity-40"
              >
                取消
              </button>
              <button
                type="button"
                disabled={savingModeSwitch}
                onClick={() => {
                  const target = pendingModeSwitch
                  previewCanvasRef.current?.discardPendingPatches()
                  setPendingModeSwitch(null)
                  applyWorkspaceMode(target)
                }}
                className="pf-btn px-2.5 py-1.5 text-xs cursor-pointer disabled:opacity-40"
                style={{ color: 'var(--pf-danger-text)' }}
              >
                丢弃并切换
              </button>
              <button
                type="button"
                disabled={savingModeSwitch}
                onClick={async () => {
                  const target = pendingModeSwitch
                  setSavingModeSwitch(true)
                  try {
                    const ok = await previewCanvasRef.current?.savePendingPatches()
                    if (ok) {
                      setPendingModeSwitch(null)
                      applyWorkspaceMode(target)
                    }
                  } finally {
                    setSavingModeSwitch(false)
                  }
                }}
                className="pf-btn-primary px-3 py-1.5 text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-40"
              >
                {savingModeSwitch && <Loader2 className="w-3 h-3 animate-spin" />}
                保存并切换
              </button>
            </div>
          </div>
        </div>
      )}

      {/* QoL-6: Global Shortcuts Cheatsheet Modal */}
      {shortcutsModalOpen && (
        <div
          className="fixed inset-0 z-50 bg-black/50 backdrop-blur-xs flex items-center justify-center p-4"
          onClick={() => setShortcutsModalOpen(false)}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="pf-panel w-full max-w-lg rounded-2xl border p-5 space-y-4 shadow-2xl"
            style={{ borderColor: 'var(--pf-border-strong)' }}
          >
            <div className="flex items-center justify-between gap-3">
              <div>
                <h3 className="text-sm font-semibold" style={{ color: 'var(--pf-text)' }}>
                  快捷键速查
                </h3>
                <p className="text-[11px] mt-0.5" style={{ color: 'var(--pf-text-muted)' }}>
                  输入框聚焦时自动跳过字母/数字快捷键，避免干扰打字
                </p>
              </div>
              <button
                type="button"
                onClick={() => setShortcutsModalOpen(false)}
                className="pf-btn-ghost w-7 h-7 flex items-center justify-center cursor-pointer"
                aria-label="关闭快捷键速查"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs">
              {[
                { key: 'Alt + 1', desc: '切换到「交互定义」模式' },
                { key: 'Alt + 2', desc: '切换到「控件编辑」模式' },
                { key: 'Alt + 3', desc: '切换到全屏「演示」模式' },
                { key: 'Alt + S', desc: '定义模式切换画布吸管点选' },
                { key: 'Ctrl / ⌘ + Z', desc: '编辑模式单步撤回微调' },
                { key: 'Shift + 1', desc: '画布缩放一键适应并居中' },
                { key: 'Space + 拖拽', desc: '抓手平移画布（中键亦可）' },
                { key: 'Ctrl / ⌘ + 滚轮', desc: '画布无极放大 / 缩小' },
                { key: '?', desc: '打开或关闭快捷键速查' },
                { key: 'Esc', desc: '取消吸管 / 退出演示 / 清选' },
              ].map((item) => (
                <div
                  key={item.key}
                  className="flex items-center justify-between gap-2 px-2.5 py-2 rounded-lg border"
                  style={{ borderColor: 'var(--pf-divider)', backgroundColor: 'var(--pf-bg-subtle)' }}
                >
                  <span className="truncate" style={{ color: 'var(--pf-text-secondary)' }}>
                    {item.desc}
                  </span>
                  <kbd
                    className="px-1.5 py-0.5 rounded border text-[10px] font-mono shrink-0"
                    style={{
                      borderColor: 'var(--pf-border-strong)',
                      backgroundColor: 'var(--pf-bg-panel)',
                      color: 'var(--pf-text)',
                    }}
                  >
                    {item.key}
                  </kbd>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* Modals */}
      <ElementLibraryModal
        open={elementModalMode !== null}
        mode={elementModalMode || 'manage'}
        initialSelectedIds={attachedElements.map((e) => e.id)}
        onClose={() => {
          setElementModalMode(null)
          refreshSharedElements()
        }}
        onConfirmPick={updateSharedSelection}
        onOpenDeconstruct={() => {
          setElementModalMode(null)
          setDeconstructModalOpen(true)
        }}
        onToast={toast}
      />

      <DesignLibraryModal
        open={designLibraryOpen}
        mode={designLibraryMode}
        currentWorkspaceProjectName={activeProject?.name}
        initialUploadFile={designLibraryUploadFile}
        maxSelectCount={isFullPageBuild ? 1 : Math.max(0, maxReferences - referenceDesigns.length)}
        isFullPageBuild={isFullPageBuild}
        existingHashes={referenceDesigns.map((rd) => rd.image_hash)}
        canDeconstruct={canAttachDesign}
        onClose={() => {
          setDesignLibraryOpen(false)
          setDesignLibraryUploadFile(null)
        }}
        onPickVersion={handlePickFromLibrary}
        onPickMultiple={handlePickMultipleFromLibrary}
        onDeconstructVersion={(picked) => {
          if (!canAttachDesign) {
            toast('当前页面不支持拆图元（联调页或已绑定 MasterGo 快照）', 'error')
            return
          }
          setDeconstructInitialRef({
            source_hash: picked.version.image_hash,
            image_url: picked.version.image_url,
            width: picked.version.width,
            height: picked.version.height,
            name: picked.asset.name,
            design_asset_id: picked.asset.id,
            design_version_id: picked.version.id,
            design_version_num: picked.version.version_num,
            version_label: picked.version.version_label,
          })
          setDesignLibraryOpen(false)
          setDeconstructModalOpen(true)
        }}
        onToast={toast}
      />

      <DesignDeconstructModal
        key={effectivePageId}
        open={deconstructModalOpen}
        projectId={activeProjectId}
        sharedElements={sharedElements}
        initialLibraryRef={deconstructInitialRef}
        onOpenDesignLibraryPick={() => {
          setDeconstructModalOpen(false)
          setDesignLibraryUploadFile(null)
          setDesignLibraryMode('deconstruct_pick')
          setDesignLibraryOpen(true)
        }}
        onClose={() => {
          setDeconstructModalOpen(false)
          setDeconstructInitialRef(null)
        }}
        onBringToChat={({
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
          const limit = maxReferencesRef.current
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
          } else if (limit === 1 && current.length >= 1) {
            if (!window.confirm('当前模式仅支持 1 张设计稿，确定替换为本次拆解的设计稿吗？')) {
              return
            }
            replacedOld = [...current]
            nextRefs = [newEntry]
          } else if (hasExistingDeconstruct && (privateAssets.length > 0 || sharedPlacements.length > 0)) {
            // M4 guard: avoid mixing deconstructed crops from multiple designs
            if (!window.confirm('当前已带入另一张设计稿的拆解图元，确定替换为本次拆解的设计稿吗？')) {
              return
            }
            replacedOld = [...current]
            nextRefs = [newEntry]
          } else if (current.length >= limit) {
            toast(`单次迭代最多支持挂载 ${limit} 张参考设计稿，请先移除已有设计稿`, 'error')
            return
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
        }}
        onSharedElementsUpdated={refreshSharedElements}
        onOpenByokModal={() => setByokModalOpen(true)}
        onToast={toast}
      />

      <MasterGoImportModal
        open={masterGoModalOpen}
        projectId={activeProjectId}
        pageId={effectivePageId}
        masterGoTokenConfigured={Boolean(byokStatus?.mastergo_token_configured)}
        initialBundle={activeMasterGoBundle || recoverableMasterGoBundle}
        onClose={() => setMasterGoModalOpen(false)}
        onOpenSettings={() => {
          setByokFocusSection('mastergo')
          setByokModalOpen(true)
        }}
        onApplyBundleToChat={(bundle) => {
          if (!bindMasterGoBundle(bundle)) return
          if (bundle.prefill_prompt) {
            setPromptDraft(bundle.prefill_prompt)
          }
          toast(`已将 MasterGo 快照「${bundle.frame_name || bundle.layer_id}」填入对话，请确认或补充业务说明后发送`, 'success')
        }}
        onToast={toast}
      />

      <ApiKeyModal
        open={byokModalOpen}
        status={byokStatus}
        focusSection={byokFocusSection}
        onClose={() => {
          setByokModalOpen(false)
          setByokFocusSection(null)
        }}
        onUpdated={(next) => setByokStatus(next)}
      />

      {sfsTargets && activeProject && (
        <SfsGeneratorModal
          project={activeProject}
          activePage={activePage}
          versions={versions}
          selectedVersion={selectedVersion}
          initialTargets={sfsTargets}
          pageControls={pageControls}
          defaultSkill={byokStatus?.harness?.sfs_skill}
          previewHtml={previewHtml}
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
        onToast={toast}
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
