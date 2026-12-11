import React, { useCallback, useEffect, useRef, useState } from 'react'
import { Loader2 } from 'lucide-react'
import { api, ApiError, subscribeRunStream } from './api'
import { ApiKeyModal } from './components/ApiKeyModal'
import { ChatTracePane } from './components/ChatTracePane'
import { DesignDeconstructModal } from './components/DesignDeconstructModal'
import { ElementLibraryModal } from './components/ElementLibraryModal'
import { ImportHtmlModal } from './components/ImportHtmlModal'
import { SfsGeneratorModal } from './components/SfsGeneratorModal'
import { LoginPage } from './components/LoginPage'
import { PreviewCanvas } from './components/PreviewCanvas'
import { loadV0DirectPrompt, PromptConfigModal } from './components/PromptConfigModal'
import { StudioRailAndNav, type NavTab } from './components/StudioRailAndNav'
import { TopBar } from './components/TopBar'
import { getShellArchetypeMeta } from './themes'
import {
  VIEWPORT_PRESETS,
  type CroppedAssetOut,
  type ExperimentProfile,
  type ImportHtmlOut,
  type Project,
  type ProjectDesign,
  type ProjectVersion,
  type RunItem,
  type RuntimeConfig,
  type SelectedCanvasTarget,
  type SharedElement,
  type ShellLayout,
  type ShellTheme,
  type SketchStatusOut,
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
const LAST_PROJECT_KEY = 'protoforge_last_project_v1'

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
  const [shellLayout, setShellLayout] = useState<ShellLayout>(() => {
    const saved = localStorage.getItem('protoforge_shell_layout_v1') as ShellLayout | null
    const valid: ShellLayout[] = ['floating-figma', 'split-v0', 'clinical-console', 'editorial-tabs']
    return saved && valid.includes(saved) ? saved : 'floating-figma'
  })
  const [shellTheme, setShellTheme] = useState<ShellTheme>(() => {
    const saved = localStorage.getItem('protoforge_shell_theme_v2') as ShellTheme | null
    const valid: ShellTheme[] = ['geist-light', 'figma-light', 'carbon-warm', 'clinical-dark', 'linear-dark']
    return saved && valid.includes(saved) ? saved : 'figma-light'
  })
  const [sharedElements, setSharedElements] = useState<SharedElement[]>([])

  const [projects, setProjects] = useState<Project[]>([])
  const [activeProjectId, setActiveProjectId] = useState<string | null>(null)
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
  const [sketchStatus, setSketchStatus] = useState<SketchStatusOut | null>(null)
  const [selectedSketchArtboardId, setSelectedSketchArtboardId] = useState<string | null>(null)
  const [importingSketch, setImportingSketch] = useState(false)
  const [compilingSketch, setCompilingSketch] = useState(false)
  const [draftingSketchPrompt, setDraftingSketchPrompt] = useState(false)
  const [projectDesigns, setProjectDesigns] = useState<ProjectDesign[]>([])
  const [selectedDesignIds, setSelectedDesignIds] = useState<string[]>([])
  const [uploadingDesigns, setUploadingDesigns] = useState(false)
  const [sseState, setSseState] = useState<'idle' | 'connected' | 'reconnecting'>('idle')

  // Figma/Linear Studio Chrome state
  const [activeNav, setActiveNav] = useState<NavTab>(null)
  const [createFormOpen, setCreateFormOpen] = useState(false)
  const [focusMode, setFocusMode] = useState(false)
  const [elementModalMode, setElementModalMode] = useState<'pick' | 'manage' | null>(null)
  const [deconstructModalOpen, setDeconstructModalOpen] = useState(false)
  const [byokModalOpen, setByokModalOpen] = useState(false)
  const [promptModalOpen, setPromptModalOpen] = useState(false)
  const [importModalOpen, setImportModalOpen] = useState(false)
  const [sfsModalOpen, setSfsModalOpen] = useState(false)

  // Resizable split-pane ratio (left artboard canvas % of main stage)
  const [leftRatio, setLeftRatio] = useState<number>(() => {
    const saved = Number(localStorage.getItem(SPLIT_STORAGE_KEY))
    return saved >= 35 && saved <= 80 ? saved : 66
  })
  const splitContainerRef = useRef<HTMLDivElement | null>(null)
  const draggingRef = useRef(false)
  const sseUnsubRef = useRef<(() => void) | null>(null)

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
    const isDark = shellTheme === 'clinical-dark' || shellTheme === 'linear-dark'
    root.classList.toggle('dark', isDark)
    localStorage.setItem('protoforge_shell_theme_v2', shellTheme)
    const raf = requestAnimationFrame(() => {
      root.classList.remove('pf-theme-switching')
    })
    return () => cancelAnimationFrame(raf)
  }, [shellTheme])

  useEffect(() => {
    localStorage.setItem('protoforge_shell_layout_v1', shellLayout)
  }, [shellLayout])

  const archetype = getShellArchetypeMeta(shellLayout)

  const handleSelectArchetype = (nextLayout: ShellLayout) => {
    const meta = getShellArchetypeMeta(nextLayout)
    setShellLayout(nextLayout)
    setShellTheme(meta.defaultTheme)
    if (!meta.showLeftRail) {
      setActiveNav(null)
    }
  }

  const activeProject = projects.find((p) => p.id === activeProjectId) || null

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
        const target = prjs.find((p) => p.id === lastId) || prjs[0]
        setActiveProjectId(target.id)
      } else {
        setActiveProjectId(null)
        setActiveNav('projects')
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

  // 3. Load preview HTML for selected version
  const loadVersionPreview = useCallback(
    async (projectId: string, versionNum: number | null) => {
      if (!versionNum || versionNum <= 0) {
        setPreviewHtml('')
        return
      }
      setLoadingPreview(true)
      try {
        const html = await api.getVersionPreviewHtml(projectId, versionNum)
        setPreviewHtml(html)
      } catch (err) {
        toast(err instanceof Error ? err.message : '加载预览失败', 'error')
      } finally {
        setLoadingPreview(false)
      }
    },
    [toast],
  )

  // 4. Attach SSE stream with `afterSeq` catch-up
  const attachToRunStream = useCallback(
    (projectId: string, runId: string, afterSeq: number) => {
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
              api.listVersions(projectId),
            ])
            setProjects(freshProjects)
            setVersions(freshVersions)
            if (donePayload.status === 'success' && donePayload.result_version) {
              setSelectedVersion(donePayload.result_version)
              await loadVersionPreview(projectId, donePayload.result_version)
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

  // 5. Load active project state & auto-resume running SSE
  const loadProjectState = useCallback(
    async (projectId: string) => {
      sseUnsubRef.current?.()
      sseUnsubRef.current = null
      setSseState('idle')
      localStorage.setItem(LAST_PROJECT_KEY, projectId)

      setSketchStatus(null)
      setSelectedSketchArtboardId(null)
      setProjectDesigns([])
      setSelectedDesignIds([])
      try {
        const [proj, vers, runList, skStatus, designList] = await Promise.all([
          api.getProject(projectId),
          api.listVersions(projectId),
          api.listRuns(projectId),
          api.getProjectSketch(projectId).catch(() => null),
          api.listProjectDesigns(projectId).catch(() => []),
        ])
        setProjects((prev) => prev.map((p) => (p.id === proj.id ? proj : p)))
        setVersions(vers)
        setRuns(runList)
        setSketchStatus(skStatus)
        setProjectDesigns(designList)
        if (skStatus?.imported && skStatus.artboards.length > 0) {
          setSelectedSketchArtboardId(skStatus.artboards[0].id)
        }

        const targetVer =
          proj.baseline_version > 0
            ? proj.baseline_version
            : vers.length > 0
              ? vers[0].version_num
              : null
        setSelectedVersion(targetVer)
        await loadVersionPreview(projectId, targetVer)

        const runningRun = runList.find((r) => r.status === 'running')
        if (runningRun) {
          const lastSeq = runningRun.events.reduce((mx, e) => Math.max(mx, e.seq), 0)
          attachToRunStream(projectId, runningRun.id, lastSeq)
        }
      } catch (err) {
        toast(err instanceof Error ? err.message : '加载项目数据失败', 'error')
      }
    },
    [attachToRunStream, loadVersionPreview, toast],
  )

  useEffect(() => {
    if (activeProjectId) {
      loadProjectState(activeProjectId)
    } else {
      sseUnsubRef.current?.()
      setVersions([])
      setRuns([])
      setSelectedVersion(null)
      setPreviewHtml('')
    }
    return () => {
      sseUnsubRef.current?.()
    }
  }, [activeProjectId, loadProjectState])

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
  const handleCreateProject = async (name: string) => {
    try {
      const created = await api.createProject(name)
      setProjects((prev) => [created, ...prev])
      setActiveProjectId(created.id)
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
          setActiveProjectId(rest[0]?.id ?? null)
        }
        return rest
      })
      toast('项目已删除', 'info')
    } catch (err) {
      toast(err instanceof Error ? err.message : '删除项目失败', 'error')
    }
  }

  const handleSelectVersion = (v: number) => {
    setSelectedVersion(v)
    if (activeProjectId) {
      loadVersionPreview(activeProjectId, v)
    }
  }

  const handleSetBaseline = async (v: number) => {
    if (!activeProjectId) return
    try {
      const updated = await api.setBaseline(activeProjectId, v)
      setProjects((prev) => prev.map((p) => (p.id === updated.id ? updated : p)))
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
    if (!activeProjectId) return
    try {
      const baseVer = overrides?.baseVersion ?? selectedVersion ?? activeProject?.baseline_version ?? 0
      const effectivePrivate = overrides?.privateAssets ?? attachedPrivateAssets
      const effectiveRefHash =
        overrides && 'referenceImageHash' in overrides
          ? overrides.referenceImageHash ?? null
          : referenceImage?.hash ?? null
      const hasExplicitAssets =
        Boolean(overrides?.skipAutoMatch) || elementIds.length > 0 || effectivePrivate.length > 0
      const newRun = await api.createRun(activeProjectId, prompt, elementIds, {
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
        reference_image_hash: effectiveRefHash,
        reference_image_hashes: projectDesigns
          .filter((d) => selectedDesignIds.includes(d.id))
          .map((d) => d.image_hash),
        target_components: selectedCanvasTargets,
        sketch_artboard_id: selectedSketchArtboardId || null,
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
            ? { ...p, is_running: true, active_run_id: newRun.id, pending_revert_note: null }
            : p,
        ),
      )
      attachToRunStream(activeProjectId, newRun.id, 0)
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
    if (!activeProjectId || files.length === 0) return
    setUploadingDesigns(true)
    try {
      const created = await api.uploadProjectDesigns(activeProjectId, files)
      setProjectDesigns((prev) => [...prev, ...created])
      toast(`已上传 ${created.length} 张设计稿至项目设计稿池`, 'success')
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
    if (!activeProjectId) return
    try {
      const updated = await api.renameProjectDesign(activeProjectId, designId, name)
      setProjectDesigns((prev) => prev.map((d) => (d.id === updated.id ? updated : d)))
      toast('设计稿已重命名', 'success')
    } catch (err) {
      toast(err instanceof Error ? err.message : '重命名失败', 'error')
    }
  }

  const handleDeleteProjectDesign = async (designId: string) => {
    if (!activeProjectId) return
    try {
      await api.deleteProjectDesign(activeProjectId, designId)
      setProjectDesigns((prev) => prev.filter((d) => d.id !== designId))
      setSelectedDesignIds((prev) => prev.filter((id) => id !== designId))
      toast('已移除设计稿', 'info')
    } catch (err) {
      toast(err instanceof Error ? err.message : '删除设计稿失败', 'error')
    }
  }

  const handleImportSketchFile = async (file: File) => {
    if (!activeProjectId) return
    setImportingSketch(true)
    try {
      const res = await api.importProjectSketch(activeProjectId, file)
      setSketchStatus(res)
      if (res.artboards.length > 0) {
        setSelectedSketchArtboardId(res.artboards[0].id)
      }
      toast(
        `已解析 Sketch「${res.filename || file.name}」：共 ${res.artboards.length} 个画板、${res.asset_count} 张原图素材`,
        'success',
      )
    } catch (err) {
      toast(err instanceof Error ? err.message : 'Sketch 导入失败', 'error')
    } finally {
      setImportingSketch(false)
    }
  }

  const handleCompileSketchArtboard = async (artboardId: string) => {
    if (!activeProjectId) return
    setCompilingSketch(true)
    try {
      const res = await api.compileProjectSketch(activeProjectId, artboardId)
      setProjects((prev) => prev.map((p) => (p.id === res.project.id ? res.project : p)))
      const freshVersions = await api.listVersions(activeProjectId)
      setVersions(freshVersions)
      setSelectedVersion(res.version.version_num)
      await loadVersionPreview(activeProjectId, res.version.version_num)
      if (res.warnings && res.warnings.length > 0) {
        toast(`1:1 直出 V${res.version.version_num} 完成（注意：${res.warnings[0]}）`, 'info')
      } else {
        toast(`已 1:1 确定性直出基线版本 V${res.version.version_num}（零 LLM）`, 'success')
      }
    } catch (err) {
      toast(err instanceof Error ? err.message : 'Sketch 1:1 直出失败', 'error')
    } finally {
      setCompilingSketch(false)
    }
  }

  const handleDraftSketchPrompt = async (artboardId: string): Promise<boolean> => {
    if (!activeProjectId) return false
    setDraftingSketchPrompt(true)
    try {
      const existingDraft = promptDraft.trim()
      const userHint = existingDraft.length > 0 && existingDraft.length <= 300 ? existingDraft : null
      const res = await api.draftSketchPrompt(
        activeProjectId,
        artboardId,
        referenceImage?.hash ?? null,
        userHint,
      )
      setPromptDraft(res.prompt)
      toast(
        res.used_reference_image
          ? `已结合参考 PNG 与 Sketch Spec 生成重建提示词（${(res.latency_ms / 1000).toFixed(1)}s），已自动切至「从零重构」`
          : `已基于 Sketch Spec 生成重建提示词（${(res.latency_ms / 1000).toFixed(1)}s），已自动切至「从零重构」`,
        'success',
      )
      return true
    } catch (err) {
      if (err instanceof ApiError && err.status === 400 && err.message.includes('API_KEY_REQUIRED')) {
        toast('请先配置您的个人 API Key 后再生成重建提示词', 'error')
        setByokModalOpen(true)
        return false
      }
      toast(err instanceof Error ? err.message : '生成重建提示词失败', 'error')
      return false
    } finally {
      setDraftingSketchPrompt(false)
    }
  }

  const handleUploadReferencePng = async (file: File) => {
    if (!activeProjectId) return
    try {
      const uploaded = await api.uploadDeconstructImage(activeProjectId, file)
      setReferenceImage({ hash: uploaded.source_hash, url: uploaded.image_url })
      toast('已挂载视觉参考 PNG，将在本轮与 Sketch Spec 联合注入', 'success')
    } catch (err) {
      toast(err instanceof Error ? err.message : '上传参考 PNG 失败', 'error')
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
    if (!activeProjectId) return
    try {
      const newRun = await api.retryRun(run.id)
      setRuns((prev) => [...prev, newRun])
      setProjects((prev) =>
        prev.map((p) =>
          p.id === activeProjectId ? { ...p, is_running: true, active_run_id: newRun.id } : p,
        ),
      )
      attachToRunStream(activeProjectId, newRun.id, 0)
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
    if (!activeProjectId) return
    try {
      const newRun = await api.retryRun(runId, [elementId])
      setRuns((prev) => [...prev, newRun])
      setProjects((prev) =>
        prev.map((p) =>
          p.id === activeProjectId ? { ...p, is_running: true, active_run_id: newRun.id } : p,
        ),
      )
      toast('已剔除该图元，正在基于原基线重新生成...', 'info')
      attachToRunStream(activeProjectId, newRun.id, 0)
    } catch (err) {
      toast(err instanceof Error ? err.message : '剔除重跑失败', 'error')
    }
  }

  const handleRepairRuntimeError = async (errMsg: string) => {
    if (!activeProject || activeProject.is_running) return
    setFocusMode(false)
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
    await loadVersionPreview(res.project.id, res.version.version_num)
    toast(`已导入为 V${res.version.version_num}，可直接预览并继续 AI 迭代`, 'success')
  }

  const handleToggleQuickElement = (el: SharedElement) => {
    setAttachedElements((prev) =>
      prev.some((x) => x.id === el.id) ? prev.filter((x) => x.id !== el.id) : [...prev, el],
    )
  }

  const handleLogout = async () => {
    sseUnsubRef.current?.()
    await api.logout().catch(() => {})
    setUser(null)
    setProjects([])
    setActiveProjectId(null)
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
      {/* Precision Studio Top Bar */}
      <TopBar
        user={user}
        projects={projects}
        activeProject={activeProject}
        runtimeConfig={runtimeConfig}
        byokStatus={byokStatus}
        shellLayout={shellLayout}
        shellTheme={shellTheme}
        focusMode={focusMode}
        onSelectProject={(id) => setActiveProjectId(id)}
        onCreateQuickProject={() => {
          setFocusMode(false)
          setActiveNav('projects')
          setCreateFormOpen(true)
        }}
        onOpenImportHtml={() => setImportModalOpen(true)}
        onOpenSfsGenerator={() => setSfsModalOpen(true)}
        onOpenElements={() => setElementModalMode('manage')}
        onOpenPromptModal={() => setPromptModalOpen(true)}
        onOpenByokModal={() => setByokModalOpen(true)}
        onSelectArchetype={handleSelectArchetype}
        onSelectShellTheme={(t) => setShellTheme(t)}
        onToggleFocusMode={() => setFocusMode((f) => !f)}
        onLogout={handleLogout}
      />

      {/* Main Studio Area — dynamically composed per Shell Archetype */}
      <div
        className={`flex-1 min-h-0 flex overflow-hidden ${
          shellLayout === 'floating-figma' ? 'canvas-dot-grid' : ''
        }`}
      >
        {!focusMode && (archetype.showLeftRail || activeNav !== null) && (
          <StudioRailAndNav
            activeNav={activeNav}
            projects={projects}
            activeProject={activeProject}
            versions={versions}
            selectedVersion={selectedVersion}
            sharedElements={sharedElements}
            attachedElementIds={attachedElements.map((e) => e.id)}
            createFormOpen={createFormOpen}
            onSetCreateFormOpen={setCreateFormOpen}
            onToggleNav={(tab) => setActiveNav((cur) => (cur === tab ? null : tab))}
            onSelectProject={(id) => setActiveProjectId(id)}
            onCreateProject={handleCreateProject}
            onRenameProject={handleRenameProject}
            onDeleteProject={handleDeleteProject}
            onSelectVersion={handleSelectVersion}
            onSetBaseline={handleSetBaseline}
            onToggleQuickElement={handleToggleQuickElement}
            onOpenFullElements={() => setElementModalMode('manage')}
            onOpenImportHtml={() => setImportModalOpen(true)}
            onOpenSfsGenerator={() => setSfsModalOpen(true)}
            onOpenByokModal={() => setByokModalOpen(true)}
          />
        )}

        <main ref={splitContainerRef} className="flex-1 min-w-0 h-full flex relative overflow-hidden">
          {archetype.chatPosition === 'left' && !focusMode && (
            <>
              <div style={{ width: `${Math.max(24, Math.min(50, 100 - leftRatio))}%` }} className="h-full min-w-0">
                <ChatTracePane
                  project={activeProject}
                  runs={runs}
                  selectedVersion={selectedVersion}
                  runtimeConfig={runtimeConfig}
                  profiles={profiles}
                  selectedProfileId={selectedProfileId}
                  viewport={viewport}
                  shellLayout={shellLayout}
                  sseState={sseState}
                  promptDraft={promptDraft}
                  attachedElements={attachedElements}
                  attachedPrivateAssets={attachedPrivateAssets}
                  selectedCanvasTargets={selectedCanvasTargets}
                  referenceImageUrl={referenceImage?.url ?? null}
                  projectDesigns={projectDesigns}
                  selectedDesignIds={selectedDesignIds}
                  uploadingDesigns={uploadingDesigns}
                  onUploadProjectDesigns={handleUploadProjectDesigns}
                  onToggleSelectDesign={handleToggleSelectDesign}
                  onRenameProjectDesign={handleRenameProjectDesign}
                  onDeleteProjectDesign={handleDeleteProjectDesign}
                  sketchStatus={sketchStatus}
                  selectedSketchArtboardId={selectedSketchArtboardId}
                  importingSketch={importingSketch}
                  compilingSketch={compilingSketch}
                  draftingSketchPrompt={draftingSketchPrompt}
                  onSelectSketchArtboard={setSelectedSketchArtboardId}
                  onImportSketchFile={handleImportSketchFile}
                  onCompileSketchArtboard={handleCompileSketchArtboard}
                  onDraftSketchPrompt={handleDraftSketchPrompt}
                  onUploadReferencePng={handleUploadReferencePng}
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

              <div
                onMouseDown={() => {
                  draggingRef.current = true
                  document.body.style.cursor = 'col-resize'
                  document.body.style.userSelect = 'none'
                }}
                title="拖拽调整左右分栏比例"
                className="w-1.5 shrink-0 transition-colors cursor-col-resize relative group z-10"
                style={{ backgroundColor: 'var(--pf-bg-subtle)' }}
              >
                <div
                  className="absolute top-1/2 -translate-y-1/2 left-1/2 -translate-x-1/2 w-0.5 h-10 rounded-full transition"
                  style={{ backgroundColor: 'var(--pf-border-strong)' }}
                />
              </div>
            </>
          )}

          <div
            style={{
              width: focusMode
                ? '100%'
                : archetype.chatPosition === 'left'
                  ? `${100 - Math.max(24, Math.min(50, 100 - leftRatio))}%`
                  : `${leftRatio}%`,
            }}
            className="h-full min-w-0"
          >
            <PreviewCanvas
              project={activeProject}
              versions={versions}
              selectedVersion={selectedVersion}
              previewHtml={previewHtml}
              loadingPreview={loadingPreview}
              isRunning={Boolean(activeProject?.is_running)}
              viewport={viewport}
              shellLayout={shellLayout}
              onViewportChange={setViewport}
              onSelectVersion={handleSelectVersion}
              onSetBaseline={handleSetBaseline}
              onQuickPrompt={(p) => {
                setFocusMode(false)
                setPromptDraft(p)
              }}
              onOpenImportHtml={() => setImportModalOpen(true)}
              onRepairRuntimeError={handleRepairRuntimeError}
              onVisualPatched={async (res) => {
                setProjects((prev) => prev.map((p) => (p.id === res.project.id ? res.project : p)))
                setVersions((prev) => [
                  res.version,
                  ...prev.filter((v) => v.version_num !== res.version.version_num),
                ])
                setSelectedVersion(res.version.version_num)
                await loadVersionPreview(res.project.id, res.version.version_num)
                toast(`已将可视化拖拽微调写回代码，落盘新版本 V${res.version.version_num}`, 'success')
              }}
              onSelectedTargetsChange={setSelectedCanvasTargets}
              deselectTargetSignal={deselectTargetSignal}
            />
          </div>

          {archetype.chatPosition === 'right' && !focusMode && (
            <>
              {/* Draggable Split Handle */}
              <div
                onMouseDown={() => {
                  draggingRef.current = true
                  document.body.style.cursor = 'col-resize'
                  document.body.style.userSelect = 'none'
                }}
                title="拖拽调整左右分栏比例"
                className="w-1.5 shrink-0 transition-colors cursor-col-resize relative group z-10"
                style={{
                  backgroundColor:
                    shellLayout === 'floating-figma' ? 'transparent' : 'var(--pf-bg-subtle)',
                }}
              >
                <div
                  className="absolute top-1/2 -translate-y-1/2 left-1/2 -translate-x-1/2 w-0.5 h-10 rounded-full transition"
                  style={{ backgroundColor: 'var(--pf-border-strong)' }}
                />
              </div>

              <div style={{ width: `${100 - leftRatio}%` }} className="h-full min-w-0">
                <ChatTracePane
                  project={activeProject}
                  runs={runs}
                  selectedVersion={selectedVersion}
                  runtimeConfig={runtimeConfig}
                  profiles={profiles}
                  selectedProfileId={selectedProfileId}
                  viewport={viewport}
                  shellLayout={shellLayout}
                  sseState={sseState}
                  promptDraft={promptDraft}
                  attachedElements={attachedElements}
                  attachedPrivateAssets={attachedPrivateAssets}
                  selectedCanvasTargets={selectedCanvasTargets}
                  referenceImageUrl={referenceImage?.url ?? null}
                  projectDesigns={projectDesigns}
                  selectedDesignIds={selectedDesignIds}
                  uploadingDesigns={uploadingDesigns}
                  onUploadProjectDesigns={handleUploadProjectDesigns}
                  onToggleSelectDesign={handleToggleSelectDesign}
                  onRenameProjectDesign={handleRenameProjectDesign}
                  onDeleteProjectDesign={handleDeleteProjectDesign}
                  sketchStatus={sketchStatus}
                  selectedSketchArtboardId={selectedSketchArtboardId}
                  importingSketch={importingSketch}
                  compilingSketch={compilingSketch}
                  draftingSketchPrompt={draftingSketchPrompt}
                  onSelectSketchArtboard={setSelectedSketchArtboardId}
                  onImportSketchFile={handleImportSketchFile}
                  onCompileSketchArtboard={handleCompileSketchArtboard}
                  onDraftSketchPrompt={handleDraftSketchPrompt}
                  onUploadReferencePng={handleUploadReferencePng}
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
            </>
          )}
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
          // Always return cleanly to the Demo workspace stage
          setActiveNav(null)
          setAttachedPrivateAssets(privateAssets)
          const mergedSharedMap = new Map(attachedElements.map((x) => [x.id, x]))
          for (const s of linked) mergedSharedMap.set(s.id, s)
          const mergedShared = Array.from(mergedSharedMap.values())
          if (linked.length > 0) {
            setAttachedElements(mergedShared)
          }
          setReferenceImage({ hash: referenceImageHash, url: referenceImageUrl })

          const isEmptyProjectV0 = (activeProject?.current_version ?? 0) === 0 && versions.length === 0
          if (isEmptyProjectV0 && !activeProject?.is_running) {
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
              activeProject?.is_running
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

      <SfsGeneratorModal
        open={sfsModalOpen}
        project={activeProject}
        versions={versions}
        selectedVersion={selectedVersion}
        previewHtml={previewHtml}
        runs={runs}
        onClose={() => setSfsModalOpen(false)}
      />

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
