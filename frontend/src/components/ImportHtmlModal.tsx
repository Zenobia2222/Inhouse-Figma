import React, { useRef, useState } from 'react'
import { AlertCircle, CheckCircle2, FileCode2, FileUp, Loader2, ShieldCheck, X } from 'lucide-react'
import { api } from '../api'
import type { ImportHtmlOut, Project, ProjectPage } from '../types'

interface ImportHtmlModalProps {
  open: boolean
  project: Project | null
  activePage?: ProjectPage | null
  onClose: () => void
  onImported: (result: ImportHtmlOut) => void
}

export const ImportHtmlModal: React.FC<ImportHtmlModalProps> = ({
  open,
  project,
  activePage,
  onClose,
  onImported,
}) => {
  const fileRef = useRef<HTMLInputElement | null>(null)
  const [filename, setFilename] = useState('')
  const [htmlContent, setHtmlContent] = useState('')
  const [sizeBytes, setSizeBytes] = useState(0)
  const [dragging, setDragging] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  if (!open || !project) return null

  const reset = () => {
    setFilename('')
    setHtmlContent('')
    setSizeBytes(0)
    setError(null)
    setSubmitting(false)
  }

  const handleClose = () => {
    reset()
    onClose()
  }

  const loadFile = async (file: File) => {
    setError(null)
    if (!/\.html?$/i.test(file.name)) {
      setError('请选择 .html 或 .htm 单文件原型。')
      return
    }
    if (file.size > 10 * 1024 * 1024) {
      setError('单文件 HTML 不能超过 10 MB，请精简内嵌资源后重试。')
      return
    }
    const txt = await file.text()
    setFilename(file.name)
    setHtmlContent(txt)
    setSizeBytes(file.size)
  }

  const handleImport = async () => {
    if (!htmlContent.trim() || submitting) return
    setSubmitting(true)
    setError(null)
    try {
      const res = activePage
        ? await api.importPageHtml(activePage.id, filename || 'imported.html', htmlContent)
        : await api.importHtml(project.id, filename || 'imported.html', htmlContent)
      reset()
      onImported(res)
    } catch (err) {
      setError(err instanceof Error ? err.message : '导入 HTML 失败')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4">
      <div className="w-full max-w-xl max-h-[90vh] flex flex-col rounded-2xl bg-[#0e121d] border border-white/12 shadow-2xl shadow-black/80 overflow-hidden">
        {/* Header */}
        <div className="px-6 py-4 border-b border-white/[0.08] flex items-center justify-between shrink-0">
          <div className="flex items-center gap-3 min-w-0">
            <div className="w-9 h-9 rounded-xl bg-cyan-500/15 border border-cyan-400/30 flex items-center justify-center shrink-0">
              <FileUp className="w-4 h-4 text-cyan-300" />
            </div>
            <div className="min-w-0">
              <h2 className="text-base font-semibold text-white truncate">导入已有 HTML 原型</h2>
              <p className="text-xs text-slate-400 truncate">
                将本地单文件交互原型导入「{project.name}{activePage ? ` / ${activePage.name}` : ''}」，立即进入安全沙箱预览与 AI 连续迭代
              </p>
            </div>
          </div>
          <button
            onClick={handleClose}
            className="p-2 rounded-xl text-slate-400 hover:text-white hover:bg-white/[0.07] cursor-pointer shrink-0"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-6 space-y-4">
          <input
            ref={fileRef}
            type="file"
            accept=".html,.htm,text/html"
            className="hidden"
            onChange={(e) => {
              const f = e.target.files?.[0]
              if (f) loadFile(f)
            }}
          />

          <div
            onClick={() => fileRef.current?.click()}
            onDragOver={(e) => {
              e.preventDefault()
              setDragging(true)
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => {
              e.preventDefault()
              setDragging(false)
              const f = e.dataTransfer.files?.[0]
              if (f) loadFile(f)
            }}
            className={`rounded-2xl border-2 border-dashed p-7 text-center transition cursor-pointer ${
              dragging
                ? 'border-cyan-400 bg-cyan-500/10'
                : 'border-white/12 hover:border-indigo-400/50 bg-[#090c14]/80'
            }`}
          >
            {filename ? (
              <div className="space-y-2.5">
                <div className="w-11 h-11 rounded-xl bg-emerald-500/15 border border-emerald-400/30 flex items-center justify-center mx-auto">
                  <FileCode2 className="w-5 h-5 text-emerald-300" />
                </div>
                <div className="text-sm font-medium text-white truncate">{filename}</div>
                <div className="flex items-center justify-center gap-3 text-xs text-slate-400 font-mono">
                  <span>{(sizeBytes / 1024).toFixed(1)} KB</span>
                  <span>·</span>
                  <span>{htmlContent.length.toLocaleString()} 字符</span>
                </div>
                <div className="text-[11px] text-indigo-300">点击或拖入新文件可替换</div>
              </div>
            ) : (
              <div className="space-y-2.5">
                <div className="w-11 h-11 rounded-xl bg-indigo-500/15 border border-indigo-400/25 flex items-center justify-center mx-auto">
                  <FileUp className="w-5 h-5 text-indigo-300" />
                </div>
                <div className="text-sm font-medium text-slate-200">点击选择或拖拽 HTML 文件至此处</div>
                <div className="text-xs text-slate-500">支持最大 10 MB 的无外链离线单文件 HTML</div>
              </div>
            )}
          </div>

          <div className="rounded-xl p-3.5 bg-[#121625] border border-white/[0.08] space-y-1.5 text-xs text-slate-300">
            <div className="flex items-center gap-2 text-emerald-300 font-medium">
              <ShieldCheck className="w-4 h-4 shrink-0" />
              导入后自动执行 PF-003 离线安全门禁校验
            </div>
            <p className="text-[11px] text-slate-400 leading-relaxed">
              后端将校验 HTML 合法性并拦截外链 CDN 脚本/样式；通过后原子落盘为最新版本号（V{(activePage?.current_version ?? project.current_version) + 1}）并同步至工作区，不消耗大模型额度，随后即可直接发指令让 AI 迭代修改。
            </p>
          </div>

          {error && (
            <div className="rounded-xl p-3 bg-rose-500/10 border border-rose-500/30 text-xs text-rose-200 flex items-start gap-2">
              <AlertCircle className="w-4 h-4 shrink-0 mt-0.5 text-rose-400" />
              <span className="leading-relaxed">{error}</span>
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="px-6 py-3.5 border-t border-white/[0.08] bg-[#0b0e17] flex items-center justify-end gap-2 shrink-0">
          <button
            type="button"
            onClick={handleClose}
            className="px-4 py-2 rounded-xl text-xs text-slate-300 hover:bg-white/[0.06] whitespace-nowrap cursor-pointer"
          >
            取消
          </button>
          <button
            type="button"
            disabled={!htmlContent || submitting}
            onClick={handleImport}
            className="px-5 py-2 rounded-xl bg-gradient-to-r from-indigo-500 to-cyan-500 hover:brightness-110 disabled:opacity-40 text-white text-xs font-medium flex items-center gap-1.5 whitespace-nowrap shadow-md shadow-indigo-500/20 cursor-pointer"
          >
            {submitting ? (
              <>
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
                正在校验并导入...
              </>
            ) : (
              <>
                <CheckCircle2 className="w-3.5 h-3.5" />
                导入为 V{(activePage?.current_version ?? project.current_version) + 1} 并继续迭代
              </>
            )}
          </button>
        </div>
      </div>
    </div>
  )
}
