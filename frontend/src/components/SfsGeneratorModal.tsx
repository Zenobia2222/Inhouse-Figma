import React, { useEffect, useMemo, useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import rehypeSanitize from 'rehype-sanitize'
import remarkGfm from 'remark-gfm'
import { renderToStaticMarkup } from 'react-dom/server'
import {
  Check,
  Crosshair,
  Download,
  FileCode2,
  FileText,
  FolderOpen,
  Loader2,
  Maximize2,
  Minimize2,
  Sparkles,
  Upload,
  X,
} from 'lucide-react'
import { api, ApiError } from '../api'
import { TraceStream } from './TraceCard'
import { showLegacySfs } from '../documentFeatures'
import { parseControlLogic, renderRequirements } from '../utils/interactionRequirements'
import type { PageControlItem, Project, ProjectPage, ProjectVersion, SelectedCanvasTarget, SfsSource, StandardTraceEvent } from '../types'

type InputSource = SfsSource
type EditorTab = 'edit' | 'preview' | 'trace'
type Connection = 'connecting' | 'connected' | 'reconnecting'
type SfsTraceEvent = StandardTraceEvent & { receivedAt: number }

interface SummaryAttempt {
  start: number
  controls: number
  rules: number
  missing: number
  result?: { elapsed: number; message: string; failed: boolean }
}

function SummaryProgress({ attempts }: { attempts: SummaryAttempt[] }) {
  const [now, setNow] = useState(Date.now)
  const latest = attempts[0]
  useEffect(() => {
    if (!latest || latest.result) return
    const timer = window.setInterval(() => setNow(Date.now()), 250)
    return () => window.clearInterval(timer)
  }, [latest])

  return (
    <div className="flex-1 min-h-0 overflow-y-auto p-4 space-y-3 text-xs" style={{ color: 'var(--pf-text)' }}>
      {!latest && <p>点击「总结交互需求」后，这里会显示请求进度和结果。</p>}
      {attempts.map(({ start, controls, rules, missing, result }, index) => (
        <section key={start} className="rounded-lg border p-3 space-y-2" style={{ borderColor: 'var(--pf-border)', background: 'var(--pf-bg-panel)' }}>
          <div className="flex flex-wrap items-center gap-2">
            <strong>第 {attempts.length - index} 次总结</strong>
            <span style={{ color: 'var(--pf-text-muted)' }}>{new Date(start).toLocaleTimeString()}</span>
            <span className="ml-auto tabular-nums">耗时 {((result?.elapsed ?? Math.max(0, now - start)) / 1000).toFixed(1)} 秒</span>
          </div>
          <p>已选 {controls} 个控件，提交 {rules} 条交互规则{missing ? `，其中 ${missing} 个控件无描述` : ''}。</p>
          <div role="status" className="flex items-center gap-2" style={{ color: result ? result.failed ? 'var(--pf-danger-text)' : 'var(--pf-success-text)' : 'var(--pf-accent-text)' }}>
            {!result && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
            {result?.message ?? '已发起总结请求，等待服务返回分组和摘要…'}
          </div>
        </section>
      ))}
    </div>
  )
}

function formatElapsed(milliseconds: number) {
  const seconds = Math.max(0, Math.floor(milliseconds / 1000))
  return `${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒`
}

function SfsProgress({ events, started, finished, lastSignal, connection, runId, error, reconnect }: {
  events: SfsTraceEvent[]
  started: number
  finished: number | null
  lastSignal: number | null
  connection: Connection
  runId: string | null
  error: string | null
  reconnect: () => void
}) {
  const [now, setNow] = useState(Date.now)
  const list = useRef<HTMLDivElement>(null)
  const follow = useRef(true)
  useEffect(() => {
    if (finished) return
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [finished])
  useEffect(() => {
    if (follow.current && list.current) list.current.scrollTop = list.current.scrollHeight
  }, [events.length])

  const latest = events[events.length - 1]
  const elapsed = (finished ?? now) - started
  const quiet = now - (latest?.receivedAt ?? started)
  const offline = connection === 'reconnecting'
  const status = finished ? (error ? '生成失败' : '生成完成') : !runId ? '正在提交' : offline ? '正在重连' : connection === 'connecting' ? '正在连接' : '后端在线'
  const color = error ? 'var(--pf-danger-text)' : !finished && offline ? 'var(--pf-warn-text)' : finished || lastSignal ? 'var(--pf-success-text)' : 'var(--pf-accent-text)'
  return (
    <div className="min-h-0 flex-1 flex flex-col gap-3 p-4 text-xs" style={{ color: 'var(--pf-text)' }}>
      <div className="flex flex-wrap items-center gap-2" role="status">
        <span className="inline-flex items-center gap-1.5 font-semibold" style={{ color }}>
          {!finished && <Loader2 className="w-3.5 h-3.5 animate-spin" />}{status}
        </span>
        <span className="ml-auto tabular-nums">耗时 {formatElapsed(elapsed)}</span>
      </div>
      <div className="rounded-lg border p-3 space-y-1.5" style={{ borderColor: 'var(--pf-border)', background: 'var(--pf-bg-panel)' }}>
        <div className="font-medium break-words">{error || latest?.title || (runId ? '等待后台发送记录' : '正在提交分析材料')}</div>
        {!finished && <div className="text-[11px] leading-relaxed tabular-nums" style={{ color: 'var(--pf-text-muted)' }}>
          {lastSignal && `最近响应 ${Math.max(0, Math.floor((now - lastSignal) / 1000))} 秒前 · `}
          {latest && `距上次进展 ${formatElapsed(quiet)}`}
          {offline ? <div>暂时无法确认任务状态，正在自动重连。请勿重复提交。</div>
            : quiet >= 30000 && lastSignal ? <div>后端仍在响应，尚未收到新的执行记录。</div> : null}
        </div>}
        {offline && !finished && <button type="button" className="pf-btn px-2 py-1" onClick={reconnect}>立即重连</button>}
      </div>
      <div ref={list} className="min-h-0 flex-1 overflow-y-auto pr-1" onScroll={(event) => {
        const area = event.currentTarget
        follow.current = area.scrollHeight - area.scrollTop - area.clientHeight < 40
      }}>
        {events.length > 0 && <TraceStream runId={runId ?? 'sfs'} events={events} isRunning={!finished} elapsedSec={Math.floor(elapsed / 1000)} traceStyle="stepper" />}
      </div>
      {runId && <div className="text-[10px] font-mono break-all" style={{ color: 'var(--pf-text-muted)' }}>任务 ID · {runId}</div>}
    </div>
  )
}

interface SfsGeneratorModalProps {
  project: Project
  activePage: ProjectPage | null
  defaultSkill?: 'v12' | 'zh'
  versions: ProjectVersion[]
  selectedVersion: number | null
  previewHtml: string
  pageControls: PageControlItem[]
  initialTargets?: SelectedCanvasTarget[]
  onClose: () => void
}

interface ImportedSnapshot {
  name: string
  sizeBytes: number
  htmlFiles: number
  assetFiles: number
  files: File[]
}

const escapeHtml = (value: string) =>
  value.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')

const markdownToHtml = (markdown: string) =>
  renderToStaticMarkup(
    <article className="sfs-markdown-preview">
      <ReactMarkdown remarkPlugins={[remarkGfm]} rehypePlugins={[rehypeSanitize]}>
        {markdown}
      </ReactMarkdown>
    </article>,
  )

export const SfsGeneratorModal: React.FC<SfsGeneratorModalProps> = ({
  project,
  activePage,
  defaultSkill,
  versions,
  selectedVersion,
  previewHtml,
  pageControls,
  initialTargets,
  onClose: close,
}) => {
  const htmlInputRef = useRef<HTMLInputElement | null>(null)
  const folderInputRef = useRef<HTMLInputElement | null>(null)
  const [source, setSource] = useState<InputSource>(!showLegacySfs || initialTargets?.length ? 'selection' : 'latest')
  const isSelection = source === 'selection'
  const documentTitle = isSelection ? '交互需求文档' : 'SFS 文档'
  const [fullscreen, setFullscreen] = useState(false)
  const [size, setSize] = useState<{ width: number; height: number }>()
  const resizeStart = useRef({ x: 0, y: 0, width: 0, height: 0 })
  const currentVersion = activePage?.current_version ?? project.current_version
  const [version, setVersion] = useState(selectedVersion ?? currentVersion)
  const [instruction, setInstruction] = useState('')
  const [snapshot, setSnapshot] = useState<ImportedSnapshot | null>(null)
  const [controls] = useState(() => {
    const byId = new Map<string, PageControlItem>()
    for (const control of pageControls) {
      byId.set(control.pf_id, control)
    }
    for (const target of initialTargets ?? []) {
      if (!byId.has(target.pf_id)) {
        byId.set(target.pf_id, {
          pf_id: target.pf_id, label: target.component_name || target.text_preview || target.tag,
          role: target.role === 'textbox' ? 'textbox' : 'button', logic: target.logic,
          constraints: target.constraints,
        })
      }
    }
    return [...byId.values()].map(control => {
      const primary = parseControlLogic(control.logic)
      const constraints = parseControlLogic(control.constraints).filter(extra => !primary.some(rule => rule.trigger === extra.trigger))
      return {
        pf_id: control.pf_id, label: control.label,
        rules: [...primary, ...constraints].map(rule => ({
          pf_id: control.pf_id, control: control.label, trigger: rule.trigger || '交互说明', detail: rule.detail,
        })),
      }
    })
  })
  const [checkedIds, setCheckedIds] = useState(() => new Set((initialTargets?.length ? initialTargets : controls).map(target => target.pf_id)))
  const targets = useMemo(() => controls.filter(control => checkedIds.has(control.pf_id)), [controls, checkedIds])
  const rules = useMemo(() => targets.flatMap(control => control.rules), [targets])
  const missing = targets.filter(control => !control.rules.length).length
  const pageName = activePage?.name || project.name
  const localDraft = useMemo(() => renderRequirements(pageName, version, rules), [pageName, version, rules])
  const [attempts, setAttempts] = useState<SummaryAttempt[]>([])
  const organizing = attempts.length > 0 && !attempts[0].result
  const requestRef = useRef<AbortController | null>(null)
  useEffect(() => () => requestRef.current?.abort(), [])
  const [skill, setSkill] = useState<'v12' | 'zh'>(defaultSkill ?? 'v12')
  const [generatedDraft, setGeneratedDraft] = useState<string | null>(null)
  const [editedDraft, setEditedDraft] = useState<string | null>(null)
  const originalDraft = generatedDraft ?? (isSelection ? localDraft : '')
  const draft = editedDraft ?? originalDraft
  const hasManualChanges = draft !== originalDraft
  const [draftName, setDraftName] = useState('交互需求文档')
  const storageKey = `requirements:active:${project.id}:${activePage?.id ?? 'default'}:${selectedVersion}`
  const [runId, setRunId] = useState(() => isSelection ? null : sessionStorage.getItem(storageKey))
  const [tab, setTab] = useState<EditorTab>(runId ? 'trace' : isSelection ? 'preview' : 'edit')
  const [started, setStarted] = useState(() => runId ? Number(sessionStorage.getItem(`${storageKey}:start`)) || Date.now() : 0)
  const [finished, setFinished] = useState<number | null>(null)
  const [lastSignal, setLastSignal] = useState<number | null>(null)
  const [connection, setConnection] = useState<Connection>('connecting')
  const [retry, setRetry] = useState(0)
  const [trace, setTrace] = useState<SfsTraceEvent[]>([])
  const generating = started > 0 && finished === null
  const [warnings, setWarnings] = useState<string[]>([])
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!runId || !generating) return
    const progressKey = `sfs:progress:${runId}`
    const [savedSeq, savedAt] = (sessionStorage.getItem(progressKey) ?? '0:0').split(':').map(Number)
    return api.subscribeSfsRunStream(runId, {
      onTrace: (event) => {
        const replay = event.seq <= savedSeq
        const receivedAt = replay ? savedAt : Date.now()
        if (!replay) sessionStorage.setItem(progressKey, `${event.seq}:${receivedAt}`)
        setTrace((current) => current.length && current[current.length - 1].seq >= event.seq
          ? current : [...current, { ...event, receivedAt }])
      },
      onConnectionChange: setConnection,
      onHeartbeat: () => setLastSignal(Date.now()),
      onDone: (payload) => {
        setFinished(Date.now())
        sessionStorage.removeItem(storageKey)
        sessionStorage.removeItem(`${storageKey}:start`)
        sessionStorage.removeItem(progressKey)
        setWarnings(payload.warnings || [])
        if (payload.status === 'success' && payload.markdown) {
          setDraftName(showLegacySfs && payload.source !== 'selection' ? 'SFS' : '交互需求文档')
          setGeneratedDraft(payload.markdown)
          setEditedDraft(null)
          setTab('preview')
        } else {
          setTab('trace')
          setError(payload.error_message_safe || '文档生成失败，请重试。')
        }
      },
    })
  }, [runId, generating, storageKey, retry])

  const availableVersions = useMemo(
    () => [...versions].sort((a, b) => b.version_num - a.version_num),
    [versions],
  )

  const unavailable = (source === 'selection' && (!rules.length || !selectedVersion))
    || (source === 'latest' && currentVersion <= 0)
    || (source === 'version' && !availableVersions.some((item) => item.version_num === version))

  const loadSnapshot = (files: FileList | File[], kind: 'html' | 'folder') => {
    const list = Array.from(files)
    const htmlFiles = list.filter((file) => /\.html?$/i.test(file.name))
    if (htmlFiles.length === 0) {
      setError(kind === 'folder' ? '该文件夹中没有 HTML 文件，请选择包含入口 HTML 的文件夹。' : '请选择 .html 或 .htm 文件。')
      return
    }
    setError(null)
    setSource(kind)
    setSnapshot({
      name: kind === 'folder' ? (htmlFiles[0].webkitRelativePath?.split('/')[0] || '导入文件夹') : htmlFiles[0].name,
      sizeBytes: list.reduce((total, file) => total + file.size, 0),
      htmlFiles: htmlFiles.length,
      assetFiles: list.length - htmlFiles.length,
      files: list,
    })
  }

  const updateScope = (next: Set<string>) => {
    if (hasManualChanges && !window.confirm('更改范围会替换你手动编辑的内容，继续吗？')) return
    setCheckedIds(next)
    setGeneratedDraft(null)
    setEditedDraft(null)
    setError(null)
    setTab('preview')
  }

  const organize = async () => {
    if (!activePage || requestRef.current || !rules.length) return
    if (hasManualChanges && !window.confirm('重新总结成功后会替换你手动编辑的内容，继续吗？')) return
    const controller = new AbortController()
    requestRef.current = controller
    const start = Date.now()
    const attempt = { start, controls: targets.length, rules: rules.length, missing }
    setAttempts(previous => [attempt, ...previous])
    const finish = (message: string, failed: boolean) => {
      const result = { elapsed: Date.now() - start, message, failed }
      setAttempts(previous => [{ ...attempt, result }, ...previous.slice(1)])
    }
    setError(null)
    setTab('trace')
    try {
      const sections = await api.organizeRequirements(activePage.id, rules, instruction.trim(), controller.signal)
      setGeneratedDraft(renderRequirements(pageName, version, rules, sections))
      setEditedDraft(null)
      finish(`总结完成，${rules.length} 条规则通过完整性校验，已按 ${targets.length - missing} 个控件整理。`, false)
      setTab('preview')
    } catch (cause) {
      if (controller.signal.aborted) {
        finish('已停止等待，已保留原文。', false)
        setTab('preview')
        return
      }
      const message = cause instanceof Error ? cause.message : 'AI 整理失败'
      finish(`${message}${cause instanceof ApiError ? `（HTTP ${cause.status}）` : ''}，已保留原文。`, true)
      setError(`${message}。已保留当前文档，可直接下载。`)
    } finally {
      requestRef.current = null
    }
  }

  const generate = async () => {
    if (isSelection) return organize()
    if (generating) return
    if (unavailable) return
    if ((source === 'html' || source === 'folder') && !snapshot) {
      setError('请先选择本地 HTML 或文件夹。')
      return
    }
    if (source === 'folder' && snapshot && snapshot.htmlFiles === 0) {
      setError('文件夹中至少需要一个 HTML 文件。')
      return
    }
    setError(null)
    setWarnings([])
    setTrace([])
    const start = Date.now()
    setRunId(null)
    setStarted(start)
    setFinished(null)
    setConnection('connecting')
    setLastSignal(null)
    setTab('trace')
    try {
      const input = {
        source,
        version_num: source === 'version' ? version : undefined,
        include_session: false,
        instruction: instruction.trim(),
        files: source === 'html' || source === 'folder' ? snapshot?.files : undefined,
        skill_override: skill,
      }
      const run = activePage
        ? await api.createPageSfsRun(activePage.id, input)
        : await api.createSfsRun(project.id, input)
      sessionStorage.setItem(storageKey, run.id)
      sessionStorage.setItem(`${storageKey}:start`, String(start))
      setRunId(run.id)
    } catch (cause) {
      setFinished(Date.now())
      setError(cause instanceof Error ? cause.message : '文档任务提交失败，请重试。')
    }
  }

  const download = (format: 'md' | 'html') => {
    if (!draft.trim()) return
    const filename = `${project.name}_${draftName}.${format}`
    const body = format === 'md'
      ? draft
      : `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>${escapeHtml(filename)}</title><style>body{max-width:1000px;margin:40px auto;padding:0 24px;font:15px/1.7 system-ui;color:#1f2937}table{width:100%;border-collapse:collapse}th,td{border:1px solid #d1d5db;padding:8px;text-align:left;vertical-align:top}th{background:#f3f4f6}h1,h2,h3{margin-top:1.4em}</style></head><body>${markdownToHtml(draft)}</body></html>`
    const blob = new Blob([body], { type: format === 'md' ? 'text/markdown;charset=utf-8' : 'text/html;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = filename
    anchor.click()
    URL.revokeObjectURL(url)
  }

  const sourceCards: { id: InputSource; label: string; detail: string; icon: React.ReactNode }[] = [
    { id: 'selection', label: '交互需求文档', detail: `${targets.length} 个已选组件`, icon: <Crosshair className="w-4 h-4" /> },
    { id: 'latest', label: '当前最新产物', detail: currentVersion > 0 ? `V${currentVersion}` : '暂无版本', icon: <Sparkles className="w-4 h-4" /> },
    { id: 'version', label: '指定历史版本', detail: `${availableVersions.length} 个版本可选`, icon: <FileText className="w-4 h-4" /> },
    { id: 'html', label: '导入 HTML', detail: '单文件快照', icon: <FileCode2 className="w-4 h-4" /> },
    { id: 'folder', label: '导入文件夹', detail: 'HTML + 静态资源', icon: <FolderOpen className="w-4 h-4" /> },
  ]

  return (
    <div className="fixed inset-0 z-50 bg-black/65 backdrop-blur-sm flex items-center justify-center">
      <div role="dialog" aria-modal="true" aria-label={`导出${documentTitle}`}
        className={`relative flex flex-col overflow-hidden border shadow-2xl ${fullscreen ? 'w-full h-full' : 'rounded-2xl max-w-[96vw] max-h-[96dvh]'}`}
        style={{ backgroundColor: 'var(--pf-bg-panel)', borderColor: 'var(--pf-border)', containerType: 'inline-size',
          ...(!fullscreen && (size ?? { width: 'min(1200px, 94vw)', height: 'min(900px, 92dvh)' })) }}>
        <div className="px-4 sm:px-6 py-3.5 border-b flex items-center justify-between gap-3 shrink-0" style={{ borderColor: 'var(--pf-border)' }}>
          <div className="flex items-center gap-3 min-w-0">
            <div className="w-9 h-9 rounded-xl flex items-center justify-center shrink-0" style={{ backgroundColor: 'var(--pf-accent-soft)', color: 'var(--pf-accent-text)' }}><Sparkles className="w-4 h-4" /></div>
            <div className="min-w-0"><h2 className="text-sm sm:text-base font-semibold truncate" style={{ color: 'var(--pf-text)' }}>导出{documentTitle}</h2><p className="text-[11px] truncate" style={{ color: 'var(--pf-text-muted)' }}>{project.name} · {activePage?.name ?? '默认页面'}{isSelection && selectedVersion ? ` · 画布 V${selectedVersion}` : ''}</p></div>
          </div>
          <div className="flex items-center shrink-0">
            <button type="button" title={fullscreen ? '还原窗口' : '全屏'} onClick={() => setFullscreen(value => !value)} className="pf-btn-ghost p-2 cursor-pointer">
              {fullscreen ? <Minimize2 size={16} /> : <Maximize2 size={16} />}
            </button>
            <button type="button" title="关闭" onClick={close} className="pf-btn-ghost p-2 cursor-pointer"><X className="w-4 h-4" /></button>
          </div>
        </div>

        <div className="flex-1 min-h-0 overflow-y-auto p-4 sm:p-6">
          <div className="requirements-layout grid gap-5">
            <fieldset disabled={generating || organizing} className="space-y-4 min-w-0 overflow-y-auto pr-2">
              {showLegacySfs && <>
              <div><div className="text-xs font-semibold" style={{ color: 'var(--pf-text)' }}>1. 选择分析输入</div><div className="text-[11px] mt-1" style={{ color: 'var(--pf-text-muted)' }}>完整 Demo 作为一个整体快照处理，不拆成孤立文件。</div></div>
              <div className="grid grid-cols-2 gap-2">
                {sourceCards.map((card) => {
                  const active = source === card.id
                  return <button key={card.id} type="button" onClick={() => { setSource(card.id); setError(null) }} className={`text-left p-3 border transition cursor-pointer ${active ? 'pf-btn-accent-soft' : 'pf-card-interactive'}`} style={{ borderRadius: 'var(--pf-radius-md)', borderColor: active ? 'var(--pf-accent-border)' : 'var(--pf-border)' }}><div className="flex items-center justify-between gap-2"><span style={{ color: active ? 'var(--pf-accent-text)' : 'var(--pf-text-secondary)' }}>{card.icon}</span>{active && <Check className="w-3.5 h-3.5" style={{ color: 'var(--pf-accent)' }} />}</div><div className="text-xs font-medium mt-2" style={{ color: 'var(--pf-text)' }}>{card.label}</div><div className="text-[10px] mt-1" style={{ color: 'var(--pf-text-muted)' }}>{card.detail}</div></button>
                })}
              </div>

              {source === 'version' && <label className="block space-y-1.5"><span className="text-[11px] font-medium" style={{ color: 'var(--pf-text-secondary)' }}>选择版本</span><select value={version} onChange={(e) => setVersion(Number(e.target.value))} className="pf-input w-full px-2.5 py-2 text-xs">{availableVersions.map((item) => <option key={item.id} value={item.version_num}>V{item.version_num} · {item.prompt_summary || '版本快照'}</option>)}</select></label>}

              </>}
              {source === 'selection' && (
                <div className="space-y-2">
                  <div className="flex items-center justify-between text-xs">
                    <strong>导出范围 · 已选 {targets.length} / {controls.length}</strong>
                    <button type="button" className="cursor-pointer" style={{ color: 'var(--pf-accent-text)' }}
                      onClick={() => updateScope(new Set(targets.length === controls.length ? [] : controls.map(control => control.pf_id)))}>
                      {targets.length === controls.length ? '取消全选' : '全选'}
                    </button>
                  </div>
                  <div className="max-h-[32vh] overflow-y-auto rounded-lg border p-1" style={{ borderColor: 'var(--pf-border)' }}>
                    {controls.map(control => (
                      <label key={control.pf_id} className="flex items-center gap-2 p-2 cursor-pointer text-xs rounded hover:bg-[var(--pf-bg-subtle)]">
                        <input type="checkbox" checked={checkedIds.has(control.pf_id)} onChange={event => {
                          const next = new Set(checkedIds)
                          if (event.target.checked) next.add(control.pf_id)
                          else next.delete(control.pf_id)
                          updateScope(next)
                        }} />
                        <span className="break-all">{control.label}</span>
                        <span className="ml-auto shrink-0 text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>{control.rules.length ? `${control.rules.length} 条` : '无描述'}</span>
                      </label>
                    ))}
                  </div>
                  <div className="text-[11px] leading-relaxed" style={{ color: 'var(--pf-text-muted)' }}>
                    {targets.length === 0 ? '请勾选至少一个控件。' : `已整理 ${rules.length} 条规则。${missing ? `${missing} 个控件无交互描述，未写入文档。` : ''}`}
                  </div>
                </div>
              )}

              {(source === 'html' || source === 'folder') && <>
                <input ref={htmlInputRef} type="file" accept=".html,.htm,text/html" className="hidden" onChange={(e) => { if (e.target.files) loadSnapshot(e.target.files, 'html'); e.currentTarget.value = '' }} />
                <input ref={folderInputRef} type="file" multiple className="hidden" {...({ webkitdirectory: '', directory: '' } as React.InputHTMLAttributes<HTMLInputElement>)} onChange={(e) => { if (e.target.files) loadSnapshot(e.target.files, 'folder'); e.currentTarget.value = '' }} />
                <button type="button" onClick={() => (source === 'html' ? htmlInputRef.current : folderInputRef.current)?.click()} className="w-full border border-dashed p-4 text-left flex items-center gap-3 cursor-pointer transition hover:border-[var(--pf-accent)]" style={{ borderColor: 'var(--pf-border-strong)', borderRadius: 'var(--pf-radius-md)' }}><Upload className="w-4 h-4" style={{ color: 'var(--pf-accent)' }} /><span className="min-w-0"><span className="block text-xs font-medium" style={{ color: 'var(--pf-text)' }}>{snapshot ? snapshot.name : source === 'html' ? '选择 HTML 文件' : '选择包含 HTML 的文件夹'}</span><span className="block text-[10px] mt-1" style={{ color: 'var(--pf-text-muted)' }}>{snapshot ? `${snapshot.htmlFiles} 个 HTML · ${snapshot.assetFiles} 个资源 · ${(snapshot.sizeBytes / 1024).toFixed(1)} KB` : '仅在本地读取清单，当前 Mock 不上传原始文件'}</span></span></button>
              </>}

              {!isSelection && <div className="space-y-1.5">
                <span className="text-[11px] font-medium" style={{ color: 'var(--pf-text-secondary)' }}>生成风格（本次可覆盖默认）</span>
                <div className="pf-seg-track grid grid-cols-2 gap-1 p-0.5">
                  <button type="button" onClick={() => setSkill('v12')} className={`py-1.5 text-[11px] font-medium flex items-center justify-center gap-1.5 transition cursor-pointer ${skill === 'v12' ? 'pf-seg-active' : 'pf-seg-idle'}`} title="业务澄清型骨架：需求概述→需求澄清→界面交互→工作流推演→中英文定义">
                    业务澄清型（v12）
                  </button>
                  <button type="button" onClick={() => setSkill('zh')} className={`py-1.5 text-[11px] font-medium flex items-center justify-center gap-1.5 transition cursor-pointer ${skill === 'zh' ? 'pf-seg-active' : 'pf-seg-idle'}`} title="固定模板型：需求目标→功能描述→字段资源→界面设计">
                    模板套填型（zh）
                  </button>
                </div>
                <p className="text-[10px] leading-relaxed" style={{ color: 'var(--pf-text-muted)' }}>
                  业务澄清型基于真实 UIH 飞书 SFS 骨架，聚焦业务语义与工作流推演，禁止输出 CSS/SVG 等实现细节；模板套填型沿用原 reverse-sfs-zh 固定章节。默认风格可在「提示词配置中心 → SFS 生成规则」修改。
                </p>
              </div>}

              <label className="block space-y-1.5"><span className="text-[11px] font-medium" style={{ color: 'var(--pf-text-secondary)' }}>AI 整理偏好（可选）</span><textarea value={instruction} onChange={(e) => setInstruction(e.target.value)} rows={3} maxLength={1000} placeholder="例如：用一句话概括每个控件的交互响应。" className="pf-input w-full px-2.5 py-2 text-xs resize-none" /></label>

              {error && <div className="text-[11px] leading-relaxed p-2.5 rounded-lg" style={{ color: 'var(--pf-danger-text)', backgroundColor: 'var(--pf-danger-bg)', border: '1px solid var(--pf-danger-border)' }}>{error}</div>}
              <button type="button" disabled={organizing || generating || unavailable || (isSelection && !activePage)} onClick={generate} className="pf-btn w-full py-2 text-xs font-medium flex items-center justify-center gap-1.5 cursor-pointer disabled:opacity-40">
                {generating || organizing ? <><Loader2 className="w-3.5 h-3.5 animate-spin" />正在整理…</> : <><Sparkles className="w-3.5 h-3.5" />{isSelection ? '总结交互需求' : `导出${documentTitle}`}</>}
              </button>
            </fieldset>

            <section className="min-w-0 min-h-[420px] flex flex-col border overflow-hidden" style={{ borderColor: 'var(--pf-border)', borderRadius: 'var(--pf-radius-md)', backgroundColor: 'var(--pf-bg-subtle)' }}>
              <div className="px-3 py-2 border-b flex items-center justify-between gap-2 shrink-0 flex-wrap" style={{ borderColor: 'var(--pf-border)' }}>
                <div className="flex items-center gap-1">
                  {(['edit', 'preview', 'trace'] as const).map((item) => (
                    <button key={item} type="button" disabled={item === 'trace' ? !isSelection && !started : (organizing && item === 'edit') || (generating && !draft)}
                      onClick={() => setTab(item)} aria-pressed={tab === item}
                      className={`px-2.5 py-1.5 text-[11px] cursor-pointer disabled:opacity-40 ${tab === item ? 'pf-btn-accent-soft font-medium' : 'pf-btn-ghost'}`}>
                      {item === 'edit' ? '在线编辑' : item === 'preview' ? '在线浏览' : '执行记录'}
                    </button>
                  ))}
                </div>
                <div className="flex items-center gap-1">
                  {organizing && <button type="button" className="pf-btn px-2 py-1.5 text-[11px] cursor-pointer" onClick={() => requestRef.current?.abort()}>停止等待</button>}
                  <button type="button" disabled={!draft} onClick={() => download('md')} title="导出 Markdown" className="pf-btn-primary flex items-center gap-1 px-2 py-1.5 text-[11px] disabled:opacity-35 cursor-pointer"><Download className="w-3.5 h-3.5" />Markdown</button>
                  <button type="button" disabled={!draft} onClick={() => download('html')} title="导出 HTML" className="pf-btn flex items-center gap-1 px-2 py-1.5 text-[11px] disabled:opacity-35 cursor-pointer"><FileCode2 className="w-3.5 h-3.5" />HTML</button>
                </div>
              </div>
              {tab === 'trace' && isSelection ? <SummaryProgress attempts={attempts} /> : tab === 'trace' ? (
                <SfsProgress events={trace} started={started} finished={finished} connection={connection} lastSignal={lastSignal}
                  runId={runId} error={error} reconnect={() => setRetry((count) => count + 1)} />
              ) : <>
              <div className="flex-1 min-h-0 p-3">
                {tab === 'edit' && (draft || editedDraft !== null) ? (
                  <textarea value={draft} onChange={event => setEditedDraft(event.target.value)} className="w-full h-full resize-none border rounded-lg p-4 text-xs leading-relaxed font-mono focus:outline-none" style={{ color: 'var(--pf-text)', backgroundColor: 'var(--pf-bg-input)', borderColor: 'var(--pf-border)' }} />
                ) : draft ? (
                  <article className="sfs-markdown-preview h-full overflow-y-auto rounded-lg border p-4" style={{ color: 'var(--pf-text-secondary)', backgroundColor: 'var(--pf-bg-input)', borderColor: 'var(--pf-border)' }}>
                    <ReactMarkdown remarkPlugins={[remarkGfm]} rehypePlugins={[rehypeSanitize]}>{draft}</ReactMarkdown>
                  </article>
                ) : (
                  <div className="h-full flex flex-col items-center justify-center text-center gap-3" style={{ color: 'var(--pf-text-muted)' }}>
                    <FileText className="w-8 h-8 opacity-50" />
                    <div className="text-xs">{!isSelection ? '生成后将在这里显示文档' : editedDraft === '' ? '编辑内容为空' : targets.length ? '所选控件没有可导出的交互描述，请调整范围。' : '请在左侧勾选控件。'}</div>
                  </div>
                )}
              </div>
              {!isSelection && previewHtml && !draft && <div className="px-3 pb-3 text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>当前预览版本已有 HTML 产物，可作为生成来源。</div>}
              </>}
              {warnings.length > 0 && <div className="px-4 py-2 text-[11px] max-h-24 overflow-y-auto break-words" style={{ color: 'var(--pf-warn-text)' }}>{warnings.join(' · ')}</div>}
            </section>
          </div>
        </div>
        <div className="px-4 sm:px-6 py-3 border-t flex items-center justify-between gap-3 shrink-0" style={{ borderColor: 'var(--pf-border)' }}><span className="text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>草稿编辑仅保留在当前弹窗，关闭前请下载保存。</span><button type="button" onClick={close} className="pf-btn px-3.5 py-1.5 text-xs cursor-pointer">关闭</button></div>
        {!fullscreen && <div title="拖动调整窗口大小" className="absolute right-0 bottom-0 w-5 h-5 cursor-nwse-resize touch-none select-none"
          onPointerDown={event => {
            const bounds = event.currentTarget.parentElement!.getBoundingClientRect()
            resizeStart.current = { x: event.clientX, y: event.clientY, width: bounds.width, height: bounds.height }
            event.currentTarget.setPointerCapture(event.pointerId)
          }}
          onPointerMove={event => {
            if (!event.currentTarget.hasPointerCapture(event.pointerId)) return
            const start = resizeStart.current
            setSize({
              width: Math.min(innerWidth * 0.96, Math.max(420, start.width + 2 * (event.clientX - start.x))),
              height: Math.min(innerHeight * 0.96, Math.max(360, start.height + 2 * (event.clientY - start.y))),
            })
          }}>
          <svg viewBox="0 0 20 20" stroke="var(--pf-text-muted)" strokeWidth="1.5"><path d="M2 15L15 2M7 15L15 7" /></svg>
        </div>}
      </div>
    </div>
  )
}
