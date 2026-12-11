import React, { useMemo, useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import rehypeSanitize from 'rehype-sanitize'
import remarkGfm from 'remark-gfm'
import { renderToStaticMarkup } from 'react-dom/server'
import {
  Check,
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
import type { Project, ProjectPage, ProjectVersion, RunItem, SfsRunItem, SfsSource } from '../types'

type InputSource = SfsSource
type EditorTab = 'edit' | 'preview'

interface SfsGeneratorModalProps {
  open: boolean
  project: Project | null
  activePage?: ProjectPage | null
  versions: ProjectVersion[]
  selectedVersion: number | null
  previewHtml: string
  runs: RunItem[]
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
  open,
  project,
  activePage,
  versions,
  selectedVersion,
  previewHtml,
  runs,
  onClose,
}) => {
  const htmlInputRef = useRef<HTMLInputElement | null>(null)
  const folderInputRef = useRef<HTMLInputElement | null>(null)
  const [source, setSource] = useState<InputSource>('latest')
  const effectiveCurrentVersion = activePage?.current_version ?? project?.current_version ?? 0
  const [version, setVersion] = useState(selectedVersion || effectiveCurrentVersion || 0)
  const [useSession, setUseSession] = useState(true)
  const [instruction, setInstruction] = useState('')
  const [snapshot, setSnapshot] = useState<ImportedSnapshot | null>(null)
  const [draft, setDraft] = useState('')
  const [tab, setTab] = useState<EditorTab>('edit')
  const [generating, setGenerating] = useState(false)
  const [activeRunId, setActiveRunId] = useState<string | null>(null)
  const [trace, setTrace] = useState<string[]>([])
  const [warnings, setWarnings] = useState<string[]>([])
  const [error, setError] = useState<string | null>(null)

  const sessionSummary = useMemo(() => {
    const completed = runs.filter((run) => run.status !== 'running')
    if (completed.length === 0) return '当前 session 暂无已完成的聊天任务。'
    const lines = completed.slice(-6).map((run, index) => {
      const status = run.status === 'success' ? '成功' : run.status === 'timeout' ? '超时' : run.status === 'cancelled' ? '已取消' : '失败'
      return `${index + 1}. [${status}] ${run.prompt.trim().replace(/\\s+/g, ' ').slice(0, 120)}`
    })
    return `当前 session 包含 ${completed.length} 条已完成任务：\\n${lines.join('\\n')}`
  }, [runs])

  const availableVersions = useMemo(
    () => [...versions].sort((a, b) => b.version_num - a.version_num),
    [versions],
  )

  if (!open || !project) return null

  const reset = () => {
    setSource('latest')
    setVersion(selectedVersion || effectiveCurrentVersion || 0)
    setUseSession(true)
    setInstruction('')
    setSnapshot(null)
    setDraft('')
    setTab('edit')
    setGenerating(false)
    setActiveRunId(null)
    setTrace([])
    setWarnings([])
    setError(null)
  }

  const close = () => {
    reset()
    onClose()
  }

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
    setGenerating(true)
    try {
      const sfsPayload = {
        source,
        version_num: source === 'latest' || source === 'version' ? (source === 'latest' ? effectiveCurrentVersion : version) : undefined,
        include_session: useSession,
        instruction: instruction.trim(),
        files: snapshot?.files,
      }
      const run = activePage
        ? await api.createPageSfsRun(activePage.id, sfsPayload)
        : await api.createSfsRun(project.id, sfsPayload)
      setActiveRunId(run.id)
      const unsubscribe = api.subscribeSfsRunStream(run.id, {
        onTrace: (event) => setTrace((current) => [...current, `${event.title}${event.detail ? `：${event.detail}` : ''}`]),
        onDone: (payload) => {
          unsubscribe()
          setGenerating(false)
          setActiveRunId(null)
          if (payload.status === 'success' && payload.markdown) {
            setDraft(payload.markdown)
            setWarnings(payload.warnings || [])
            setTab('preview')
          } else {
            setError(payload.error_message_safe || 'SFS 生成失败，请重试。')
          }
        },
      })
    } catch (cause) {
      setGenerating(false)
      setActiveRunId(null)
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
    { id: 'latest', label: '当前最新产物', detail: project.current_version > 0 ? `V${project.current_version}` : '暂无版本', icon: <Sparkles className="w-4 h-4" /> },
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
            <div className="min-w-0"><h2 className="text-sm sm:text-base font-semibold truncate" style={{ color: 'var(--pf-text)' }}>生成 SFS 文档</h2><p className="text-[11px] truncate" style={{ color: 'var(--pf-text-muted)' }}>Mock 原型 · 产物快照、会话上下文与本地素材可组合输入</p></div>
          </div>
          <button type="button" onClick={close} className="pf-btn-ghost p-2 cursor-pointer"><X className="w-4 h-4" /></button>
        </div>

        <div className="flex-1 min-h-0 overflow-y-auto p-4 sm:p-6">
          <div className="grid grid-cols-1 lg:grid-cols-[minmax(290px,360px)_minmax(0,1fr)] gap-5 h-full">
            <section className="space-y-4 min-w-0">
              <div><div className="text-xs font-semibold" style={{ color: 'var(--pf-text)' }}>1. 选择分析输入</div><div className="text-[11px] mt-1" style={{ color: 'var(--pf-text-muted)' }}>完整 Demo 作为一个整体快照处理，不拆成孤立文件。</div></div>
              <div className="grid grid-cols-2 gap-2">
                {sourceCards.map((card) => {
                  const active = source === card.id
                  return <button key={card.id} type="button" onClick={() => { setSource(card.id); setError(null) }} className={`text-left p-3 border transition cursor-pointer ${active ? 'pf-btn-accent-soft' : 'pf-card-interactive'}`} style={{ borderRadius: 'var(--pf-radius-md)', borderColor: active ? 'var(--pf-accent-border)' : 'var(--pf-border)' }}><div className="flex items-center justify-between gap-2"><span style={{ color: active ? 'var(--pf-accent-text)' : 'var(--pf-text-secondary)' }}>{card.icon}</span>{active && <Check className="w-3.5 h-3.5" style={{ color: 'var(--pf-accent)' }} />}</div><div className="text-xs font-medium mt-2" style={{ color: 'var(--pf-text)' }}>{card.label}</div><div className="text-[10px] mt-1" style={{ color: 'var(--pf-text-muted)' }}>{card.detail}</div></button>
                })}
              </div>

              {source === 'version' && <label className="block space-y-1.5"><span className="text-[11px] font-medium" style={{ color: 'var(--pf-text-secondary)' }}>选择版本</span><select value={version} onChange={(e) => setVersion(Number(e.target.value))} className="pf-input w-full px-2.5 py-2 text-xs">{availableVersions.map((item) => <option key={item.id} value={item.version_num}>V{item.version_num} · {item.prompt_summary || '版本快照'}</option>)}</select></label>}

              {(source === 'html' || source === 'folder') && <>
                <input ref={htmlInputRef} type="file" accept=".html,.htm,text/html" className="hidden" onChange={(e) => { if (e.target.files) loadSnapshot(e.target.files, 'html'); e.currentTarget.value = '' }} />
                <input ref={folderInputRef} type="file" multiple className="hidden" {...({ webkitdirectory: '', directory: '' } as React.InputHTMLAttributes<HTMLInputElement>)} onChange={(e) => { if (e.target.files) loadSnapshot(e.target.files, 'folder'); e.currentTarget.value = '' }} />
                <button type="button" onClick={() => (source === 'html' ? htmlInputRef.current : folderInputRef.current)?.click()} className="w-full border border-dashed p-4 text-left flex items-center gap-3 cursor-pointer transition hover:border-[var(--pf-accent)]" style={{ borderColor: 'var(--pf-border-strong)', borderRadius: 'var(--pf-radius-md)' }}><Upload className="w-4 h-4" style={{ color: 'var(--pf-accent)' }} /><span className="min-w-0"><span className="block text-xs font-medium" style={{ color: 'var(--pf-text)' }}>{snapshot ? snapshot.name : source === 'html' ? '选择 HTML 文件' : '选择包含 HTML 的文件夹'}</span><span className="block text-[10px] mt-1" style={{ color: 'var(--pf-text-muted)' }}>{snapshot ? `${snapshot.htmlFiles} 个 HTML · ${snapshot.assetFiles} 个资源 · ${(snapshot.sizeBytes / 1024).toFixed(1)} KB` : '仅在本地读取清单，当前 Mock 不上传原始文件'}</span></span></button>
              </>}

              <label className="flex items-start gap-2.5 p-3 border cursor-pointer" style={{ borderColor: 'var(--pf-border)', borderRadius: 'var(--pf-radius-md)', backgroundColor: 'var(--pf-bg-subtle)' }}><input type="checkbox" checked={useSession} onChange={(e) => setUseSession(e.target.checked)} className="mt-0.5 accent-[var(--pf-accent)]" /><span><span className="flex items-center gap-1.5 text-xs font-medium" style={{ color: 'var(--pf-text)' }}><MessageSquareText className="w-3.5 h-3.5" />纳入当前聊天 session</span><span className="block text-[10px] leading-relaxed mt-1" style={{ color: 'var(--pf-text-muted)' }}>仅作为补充上下文摘要；正式实现不会直接暴露内部会话原始文件。</span></span></label>

              <label className="block space-y-1.5"><span className="text-[11px] font-medium" style={{ color: 'var(--pf-text-secondary)' }}>补充生成说明（可选）</span><textarea value={instruction} onChange={(e) => setInstruction(e.target.value)} rows={4} maxLength={1000} placeholder="例如：重点整理患者接诊、自动方案匹配和规则配置流程。" className="pf-input w-full px-2.5 py-2 text-xs resize-none" /></label>

              {error && <div className="text-[11px] leading-relaxed p-2.5 rounded-lg" style={{ color: 'var(--pf-danger-text)', backgroundColor: 'var(--pf-danger-bg)', border: '1px solid var(--pf-danger-border)' }}>{error}</div>}
              <button type="button" disabled={generating || (source === 'latest' && project.current_version <= 0 && versions.length === 0)} onClick={generate} className="pf-btn-primary w-full py-2.5 text-xs font-medium flex items-center justify-center gap-1.5 cursor-pointer disabled:opacity-40">{generating ? <><Loader2 className="w-3.5 h-3.5 animate-spin" />正在生成真实 SFS…</> : <><Sparkles className="w-3.5 h-3.5" />生成可编辑 SFS 草稿</>}</button>
            </section>

            <section className="min-w-0 min-h-[420px] flex flex-col border overflow-hidden" style={{ borderColor: 'var(--pf-border)', borderRadius: 'var(--pf-radius-md)', backgroundColor: 'var(--pf-bg-subtle)' }}>
              <div className="px-3 py-2 border-b flex items-center justify-between gap-2 shrink-0" style={{ borderColor: 'var(--pf-border)' }}><div className="flex items-center gap-1"><button type="button" onClick={() => setTab('edit')} className={`px-2.5 py-1.5 text-[11px] cursor-pointer ${tab === 'edit' ? 'pf-btn-accent-soft font-medium' : 'pf-btn-ghost'}`}>在线编辑</button><button type="button" onClick={() => setTab('preview')} className={`px-2.5 py-1.5 text-[11px] cursor-pointer ${tab === 'preview' ? 'pf-btn-accent-soft font-medium' : 'pf-btn-ghost'}`}>在线浏览</button></div><div className="flex items-center gap-1"><button type="button" disabled={!draft} onClick={() => download('md')} title="导出 Markdown" className="pf-btn-ghost p-1.5 disabled:opacity-35 cursor-pointer"><Download className="w-3.5 h-3.5" /></button><button type="button" disabled={!draft} onClick={() => download('html')} title="导出 HTML" className="pf-btn-ghost p-1.5 disabled:opacity-35 cursor-pointer"><FileCode2 className="w-3.5 h-3.5" /></button></div></div>
              <div className="flex-1 min-h-0 p-3">{draft ? tab === 'edit' ? <textarea value={draft} onChange={(e) => setDraft(e.target.value)} className="w-full h-full min-h-[420px] resize-none border rounded-lg p-4 text-xs leading-relaxed font-mono focus:outline-none" style={{ color: 'var(--pf-text)', backgroundColor: 'var(--pf-bg-input)', borderColor: 'var(--pf-border)' }} /> : <article className="sfs-markdown-preview h-full min-h-[420px] overflow-y-auto rounded-lg border p-4" style={{ color: 'var(--pf-text-secondary)', backgroundColor: 'var(--pf-bg-input)', borderColor: 'var(--pf-border)' }}><ReactMarkdown remarkPlugins={[remarkGfm]} rehypePlugins={[rehypeSanitize]}>{draft}</ReactMarkdown></article> : <div className="h-full min-h-[420px] flex flex-col items-center justify-center text-center gap-3" style={{ color: 'var(--pf-text-muted)' }}><FileText className="w-8 h-8 opacity-50" /><div className="text-xs">生成后将在这里显示 SFS 草稿</div><div className="text-[10px] max-w-xs leading-relaxed">右侧可直接编辑案例格式内容，确认章节结构后导出 Markdown 或 HTML。</div></div>}</div>
              {previewHtml && !draft && <div className="px-3 pb-3 text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>当前预览版本已有 HTML 产物，可作为生成来源。</div>}
            </section>
          </div>
        </div>
        <div className="px-4 sm:px-6 py-3 border-t flex items-center justify-between gap-3 shrink-0" style={{ borderColor: 'var(--pf-border)' }}><span className="text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>Mock 结果保留在当前弹窗，不会改写项目版本或原始文件。</span><button type="button" onClick={close} className="pf-btn px-3.5 py-1.5 text-xs cursor-pointer">关闭</button></div>
      </div>
    </div>
  )
}
