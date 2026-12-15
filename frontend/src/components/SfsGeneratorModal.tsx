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
  MessageSquareText,
  Sparkles,
  Upload,
  X,
} from 'lucide-react'
import { api } from '../api'
import { TraceStream } from './TraceCard'
import type { Project, ProjectPage, ProjectVersion, RunItem, SelectedCanvasTarget, SfsSource, StandardTraceEvent } from '../types'

type InputSource = SfsSource
type EditorTab = 'edit' | 'preview' | 'trace'
type Connection = 'connecting' | 'connected' | 'reconnecting'
type SfsTraceEvent = StandardTraceEvent & { receivedAt: number }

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
  runs: RunItem[]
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
  runs,
  initialTargets,
  onClose: close,
}) => {
  const htmlInputRef = useRef<HTMLInputElement | null>(null)
  const folderInputRef = useRef<HTMLInputElement | null>(null)
  const [source, setSource] = useState<InputSource>(initialTargets?.length ? 'selection' : 'latest')
  const currentVersion = activePage?.current_version ?? project.current_version
  const [version, setVersion] = useState(selectedVersion ?? currentVersion)
  const [useSession, setUseSession] = useState(true)
  const [instruction, setInstruction] = useState('')
  const [snapshot, setSnapshot] = useState<ImportedSnapshot | null>(null)
  const [targets, setTargets] = useState<SelectedCanvasTarget[]>(initialTargets || [])
  const [skill, setSkill] = useState<'v12' | 'zh'>(defaultSkill ?? 'v12')
  const [draft, setDraft] = useState('')
  const storageKey = `sfs:active:${project.id}:${activePage?.id ?? 'default'}`
  const [runId, setRunId] = useState(() => sessionStorage.getItem(storageKey))
  const [tab, setTab] = useState<EditorTab>(runId ? 'trace' : 'edit')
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
          setDraft(payload.markdown)
          setTab('preview')
        } else {
          setTab('trace')
          setError(payload.error_message_safe || 'SFS 生成失败，请重试。')
        }
      },
    })
  }, [runId, generating, storageKey, retry])

  const sessionSummary = useMemo(() => {
    const completed = runs.filter((run) => run.status !== 'running')
    if (completed.length === 0) return '当前 session 暂无已完成的聊天任务。'
    const lines = completed.slice(-6).map((run, index) => {
      const status = run.status === 'success' ? '成功' : run.status === 'timeout' ? '超时' : run.status === 'cancelled' ? '已取消' : '失败'
      return `${index + 1}. [${status}] ${run.prompt.trim().replace(/\s+/g, ' ').slice(0, 120)}`
    })
    return `当前页面包含 ${completed.length} 条已完成任务：\n${lines.join('\n')}`
  }, [runs])

  const availableVersions = useMemo(
    () => [...versions].sort((a, b) => b.version_num - a.version_num),
    [versions],
  )

  const unavailable = (source === 'selection' && (!targets.length || !selectedVersion))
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

  const generate = async () => {
    if (generating) return
    if (source === 'selection' && targets.length === 0) {
      setError('请先在画布上选中至少一个组件。')
      return
    }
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
        version_num: source === 'selection' ? selectedVersion ?? undefined : source === 'version' ? version : undefined,
        include_session: useSession,
        instruction: instruction.trim(),
        files: source === 'html' || source === 'folder' ? snapshot?.files : undefined,
        targets: source === 'selection' ? targets : undefined,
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
      setError(cause instanceof Error ? cause.message : 'SFS 任务提交失败，请重试。')
    }
  }

  const download = (format: 'md' | 'html') => {
    if (!draft.trim()) return
    const filename = `${project.name}_SFS.${format}`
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
    { id: 'selection', label: '画布选中组件', detail: targets.length > 0 ? `${targets.length} 个已选组件` : '请先在画布选中', icon: <Crosshair className="w-4 h-4" /> },
    { id: 'latest', label: '当前最新产物', detail: currentVersion > 0 ? `V${currentVersion}` : '暂无版本', icon: <Sparkles className="w-4 h-4" /> },
    { id: 'version', label: '指定历史版本', detail: `${availableVersions.length} 个版本可选`, icon: <FileText className="w-4 h-4" /> },
    { id: 'html', label: '导入 HTML', detail: '单文件快照', icon: <FileCode2 className="w-4 h-4" /> },
    { id: 'folder', label: '导入文件夹', detail: 'HTML + 静态资源', icon: <FolderOpen className="w-4 h-4" /> },
  ]

  return (
    <div className="fixed inset-0 z-50 bg-black/65 backdrop-blur-sm flex items-center justify-center p-3 sm:p-6">
      <div className="w-full max-w-6xl h-[min(900px,94vh)] flex flex-col overflow-hidden rounded-2xl border shadow-2xl" style={{ backgroundColor: 'var(--pf-bg-panel)', borderColor: 'var(--pf-border)' }}>
        <div className="px-4 sm:px-6 py-3.5 border-b flex items-center justify-between gap-3 shrink-0" style={{ borderColor: 'var(--pf-border)' }}>
          <div className="flex items-center gap-3 min-w-0">
            <div className="w-9 h-9 rounded-xl flex items-center justify-center shrink-0" style={{ backgroundColor: 'var(--pf-accent-soft)', color: 'var(--pf-accent-text)' }}><Sparkles className="w-4 h-4" /></div>
            <div className="min-w-0"><h2 className="text-sm sm:text-base font-semibold truncate" style={{ color: 'var(--pf-text)' }}>生成 SFS 文档</h2><p className="text-[11px] truncate" style={{ color: 'var(--pf-text-muted)' }}>{project.name} · {activePage?.name ?? '默认页面'}{source === 'selection' && selectedVersion ? ` · 画布 V${selectedVersion}` : ''}</p></div>
          </div>
          <button type="button" onClick={close} className="pf-btn-ghost p-2 cursor-pointer"><X className="w-4 h-4" /></button>
        </div>

        <div className="flex-1 min-h-0 overflow-y-auto p-4 sm:p-6">
          <div className="grid grid-cols-1 lg:grid-cols-[minmax(290px,360px)_minmax(0,1fr)] gap-5 h-full">
            <fieldset disabled={generating} className="space-y-4 min-w-0 lg:overflow-y-auto lg:pr-2">
              <div><div className="text-xs font-semibold" style={{ color: 'var(--pf-text)' }}>1. 选择分析输入</div><div className="text-[11px] mt-1" style={{ color: 'var(--pf-text-muted)' }}>完整 Demo 作为一个整体快照处理，不拆成孤立文件。</div></div>
              <div className="grid grid-cols-2 gap-2">
                {sourceCards.map((card) => {
                  const active = source === card.id
                  return <button key={card.id} type="button" onClick={() => { setSource(card.id); setError(null) }} className={`text-left p-3 border transition cursor-pointer ${active ? 'pf-btn-accent-soft' : 'pf-card-interactive'}`} style={{ borderRadius: 'var(--pf-radius-md)', borderColor: active ? 'var(--pf-accent-border)' : 'var(--pf-border)' }}><div className="flex items-center justify-between gap-2"><span style={{ color: active ? 'var(--pf-accent-text)' : 'var(--pf-text-secondary)' }}>{card.icon}</span>{active && <Check className="w-3.5 h-3.5" style={{ color: 'var(--pf-accent)' }} />}</div><div className="text-xs font-medium mt-2" style={{ color: 'var(--pf-text)' }}>{card.label}</div><div className="text-[10px] mt-1" style={{ color: 'var(--pf-text-muted)' }}>{card.detail}</div></button>
                })}
              </div>

              {source === 'version' && <label className="block space-y-1.5"><span className="text-[11px] font-medium" style={{ color: 'var(--pf-text-secondary)' }}>选择版本</span><select value={version} onChange={(e) => setVersion(Number(e.target.value))} className="pf-input w-full px-2.5 py-2 text-xs">{availableVersions.map((item) => <option key={item.id} value={item.version_num}>V{item.version_num} · {item.prompt_summary || '版本快照'}</option>)}</select></label>}

              {source === 'selection' && (
                <div className="space-y-2">
                  <div className="text-[11px] font-medium" style={{ color: 'var(--pf-text-secondary)' }}>已选组件（{targets.length}）</div>
                  {targets.length === 0 ? (
                    <div className="text-[11px] p-3 border border-dashed rounded-lg" style={{ color: 'var(--pf-text-muted)', borderColor: 'var(--pf-border-strong)' }}>
                      未选中组件。请关闭弹窗，在画布开启「可视化拖拽」选中组件后，点击「生成 SFS」。
                    </div>
                  ) : (
                    <div className="flex flex-wrap gap-1.5">
                      {targets.map((tc) => (
                        <div key={tc.pf_id} title={`<${tc.tag}> #${tc.pf_id}${tc.data_action ? ` · data-action=${tc.data_action}` : ''}`} className="flex items-center gap-1.5 pl-2 pr-1.5 py-0.5 rounded-md text-[11px] border" style={{ backgroundColor: 'rgba(13, 153, 255, 0.12)', borderColor: 'rgba(13, 153, 255, 0.45)', color: 'var(--pf-text)' }}>
                          <Crosshair className="w-3 h-3 shrink-0" style={{ color: '#0d99ff' }} />
                          <span className="max-w-[130px] truncate font-medium">{tc.component_name}</span>
                          <span className="text-[9px] font-mono opacity-65">#{tc.pf_id}</span>
                          <button type="button" onClick={() => setTargets((prev) => prev.filter((t) => t.pf_id !== tc.pf_id))} title="移除此组件" className="p-0.5 rounded cursor-pointer hover:opacity-75"><X className="w-3 h-3" /></button>
                        </div>
                      ))}
                    </div>
                  )}
                  <div className="text-[10px] leading-relaxed" style={{ color: 'var(--pf-text-muted)' }}>
                    组件级 SFS 沿用正式章节结构（需求目标/功能描述/字段资源/界面设计），只覆盖所选组件；不涉及的章节将标注「本次选择范围不涉及」。
                  </div>
                </div>
              )}

              {(source === 'html' || source === 'folder') && <>
                <input ref={htmlInputRef} type="file" accept=".html,.htm,text/html" className="hidden" onChange={(e) => { if (e.target.files) loadSnapshot(e.target.files, 'html'); e.currentTarget.value = '' }} />
                <input ref={folderInputRef} type="file" multiple className="hidden" {...({ webkitdirectory: '', directory: '' } as React.InputHTMLAttributes<HTMLInputElement>)} onChange={(e) => { if (e.target.files) loadSnapshot(e.target.files, 'folder'); e.currentTarget.value = '' }} />
                <button type="button" onClick={() => (source === 'html' ? htmlInputRef.current : folderInputRef.current)?.click()} className="w-full border border-dashed p-4 text-left flex items-center gap-3 cursor-pointer transition hover:border-[var(--pf-accent)]" style={{ borderColor: 'var(--pf-border-strong)', borderRadius: 'var(--pf-radius-md)' }}><Upload className="w-4 h-4" style={{ color: 'var(--pf-accent)' }} /><span className="min-w-0"><span className="block text-xs font-medium" style={{ color: 'var(--pf-text)' }}>{snapshot ? snapshot.name : source === 'html' ? '选择 HTML 文件' : '选择包含 HTML 的文件夹'}</span><span className="block text-[10px] mt-1" style={{ color: 'var(--pf-text-muted)' }}>{snapshot ? `${snapshot.htmlFiles} 个 HTML · ${snapshot.assetFiles} 个资源 · ${(snapshot.sizeBytes / 1024).toFixed(1)} KB` : '仅在本地读取清单，当前 Mock 不上传原始文件'}</span></span></button>
              </>}

              <label className="flex items-start gap-2.5 p-3 border cursor-pointer" style={{ borderColor: 'var(--pf-border)', borderRadius: 'var(--pf-radius-md)', backgroundColor: 'var(--pf-bg-subtle)' }}><input type="checkbox" checked={useSession} onChange={(e) => setUseSession(e.target.checked)} className="mt-0.5 accent-[var(--pf-accent)]" /><span><span className="flex items-center gap-1.5 text-xs font-medium" style={{ color: 'var(--pf-text)' }}><MessageSquareText className="w-3.5 h-3.5" />纳入当前聊天 session</span><span className="block text-[10px] leading-relaxed mt-1" style={{ color: 'var(--pf-text-muted)' }}>仅作为补充上下文摘要；正式实现不会直接暴露内部会话原始文件。</span></span></label>

              <div className="space-y-1.5">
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
              </div>

              <label className="block space-y-1.5"><span className="text-[11px] font-medium" style={{ color: 'var(--pf-text-secondary)' }}>补充生成说明（可选）</span><textarea value={instruction} onChange={(e) => setInstruction(e.target.value)} rows={4} maxLength={1000} placeholder="例如：重点整理患者接诊、自动方案匹配和规则配置流程。" className="pf-input w-full px-2.5 py-2 text-xs resize-none" /></label>

              {error && <div className="text-[11px] leading-relaxed p-2.5 rounded-lg" style={{ color: 'var(--pf-danger-text)', backgroundColor: 'var(--pf-danger-bg)', border: '1px solid var(--pf-danger-border)' }}>{error}</div>}
              <button type="button" disabled={generating || unavailable} onClick={generate} className="pf-btn-primary w-full py-2.5 text-xs font-medium flex items-center justify-center gap-1.5 cursor-pointer disabled:opacity-40">{generating ? <><Loader2 className="w-3.5 h-3.5 animate-spin" />正在生成 SFS…</> : source === 'selection' ? <><Sparkles className="w-3.5 h-3.5" />生成组件级 SFS 草稿 ({targets.length})</> : <><Sparkles className="w-3.5 h-3.5" />生成可编辑 SFS 草稿</>}</button>
            </fieldset>

            <section className="min-w-0 min-h-[420px] flex flex-col border overflow-hidden" style={{ borderColor: 'var(--pf-border)', borderRadius: 'var(--pf-radius-md)', backgroundColor: 'var(--pf-bg-subtle)' }}>
              <div className="px-3 py-2 border-b flex items-center justify-between gap-2 shrink-0 flex-wrap" style={{ borderColor: 'var(--pf-border)' }}>
                <div className="flex items-center gap-1">
                  {(['edit', 'preview', 'trace'] as const).map((item) => (
                    <button key={item} type="button" disabled={item === 'trace' ? !started : generating && !draft}
                      onClick={() => setTab(item)} aria-pressed={tab === item}
                      className={`px-2.5 py-1.5 text-[11px] cursor-pointer disabled:opacity-40 ${tab === item ? 'pf-btn-accent-soft font-medium' : 'pf-btn-ghost'}`}>
                      {item === 'edit' ? '在线编辑' : item === 'preview' ? '在线浏览' : `执行记录${trace.length ? ` · ${trace.length}` : ''}`}
                    </button>
                  ))}
                </div>
                <div className="flex items-center gap-1">
                  <button type="button" disabled={!draft} onClick={() => download('md')} title="导出 Markdown" className="pf-btn-ghost p-1.5 disabled:opacity-35 cursor-pointer"><Download className="w-3.5 h-3.5" /></button>
                  <button type="button" disabled={!draft} onClick={() => download('html')} title="导出 HTML" className="pf-btn-ghost p-1.5 disabled:opacity-35 cursor-pointer"><FileCode2 className="w-3.5 h-3.5" /></button>
                </div>
              </div>
              {tab === 'trace' ? (
                <SfsProgress events={trace} started={started} finished={finished} connection={connection} lastSignal={lastSignal}
                  runId={runId} error={error} reconnect={() => setRetry((count) => count + 1)} />
              ) : <>
              <div className="flex-1 min-h-0 p-3">{draft ? tab === 'edit' ? <textarea value={draft} onChange={(e) => setDraft(e.target.value)} className="w-full h-full min-h-[420px] resize-none border rounded-lg p-4 text-xs leading-relaxed font-mono focus:outline-none" style={{ color: 'var(--pf-text)', backgroundColor: 'var(--pf-bg-input)', borderColor: 'var(--pf-border)' }} /> : <article className="sfs-markdown-preview h-full min-h-[420px] overflow-y-auto rounded-lg border p-4" style={{ color: 'var(--pf-text-secondary)', backgroundColor: 'var(--pf-bg-input)', borderColor: 'var(--pf-border)' }}><ReactMarkdown remarkPlugins={[remarkGfm]} rehypePlugins={[rehypeSanitize]}>{draft}</ReactMarkdown></article> : <div className="h-full min-h-[420px] flex flex-col items-center justify-center text-center gap-3" style={{ color: 'var(--pf-text-muted)' }}><FileText className="w-8 h-8 opacity-50" /><div className="text-xs">生成后将在这里显示 SFS 草稿</div><div className="text-[10px] max-w-xs leading-relaxed">右侧可直接编辑案例格式内容，确认章节结构后导出 Markdown 或 HTML。</div></div>}</div>
              {previewHtml && !draft && <div className="px-3 pb-3 text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>当前预览版本已有 HTML 产物，可作为生成来源。</div>}
              </>}
              {warnings.length > 0 && <div className="px-4 py-2 text-[11px] max-h-24 overflow-y-auto break-words" style={{ color: 'var(--pf-warn-text)' }}>{warnings.join(' · ')}</div>}
            </section>
          </div>
        </div>
        <div className="px-4 sm:px-6 py-3 border-t flex items-center justify-between gap-3 shrink-0" style={{ borderColor: 'var(--pf-border)' }}><span className="text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>草稿编辑仅保留在当前弹窗，关闭前请下载保存。</span><button type="button" onClick={close} className="pf-btn px-3.5 py-1.5 text-xs cursor-pointer">关闭</button></div>
      </div>
    </div>
  )
}
