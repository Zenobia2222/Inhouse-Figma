import { useMemo, useState } from 'react'
import { api } from '../api'
import { HtmlStudio } from './HtmlStudio'
import type { createPageSessionGuard } from '../utils/pageSession'

interface Props {
  pageSession: ReturnType<typeof createPageSessionGuard>
  pageId: string
  onImported: () => void
}

interface Picked {
  file: File
  path: string
}

/** Drops the top-level folder name so paths are relative to the imported folder. */
function relativePath(file: File): string {
  const raw = (file as File & { webkitRelativePath?: string }).webkitRelativePath || file.name
  const parts = raw.split('/')
  return parts.length > 1 ? parts.slice(1).join('/') : parts[0]
}

export function HtmlStudioHost({ pageId, pageSession, onImported }: Props) {
  const [picked, setPicked] = useState<Picked[]>([])
  const [entry, setEntry] = useState('index.html')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [openVersion, setOpenVersion] = useState<number | null>(null)

  const htmlPaths = useMemo(
    () => picked.map((p) => p.path).filter((p) => /\.html?$/i.test(p)),
    [picked],
  )
  const entryValid = htmlPaths.includes(entry)

  function onPick(list: FileList | null) {
    setError(null)
    if (!list) return
    const items = Array.from(list).map((file) => ({ file, path: relativePath(file) }))
    setPicked(items)
    const htmls = items.map((i) => i.path).filter((p) => /\.html?$/i.test(p))
    setEntry(htmls.includes('index.html') ? 'index.html' : htmls[0] ?? '')
  }

  const upload = async () => {
    const token = pageSession.current()
    setBusy(true)
    setError(null)
    try {
      const out = await api.uploadHtmlVersion(pageId, picked, entry)
      if (!pageSession.isCurrent(token)) return
      setOpenVersion(out.version_num)
      onImported()
    } catch (e) {
      if (!pageSession.isCurrent(token)) return
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      pageSession.runIfCurrent(token, () => setBusy(false))
    }
  }

  if (openVersion !== null) {
    return <HtmlStudio pageId={pageId} versionNum={openVersion} entry={entry} />
  }

  return (
    <div className="flex flex-col gap-3 p-6 text-sm">
      <p className="text-gray-600">选择一个 HTML 文件，或选择包含 HTML 及其资源的整个文件夹。</p>
      <div className="flex flex-wrap items-center gap-2">
        <label className="rounded border px-3 py-1 cursor-pointer">
          选择 HTML 文件
          <input
            type="file"
            accept=".html,.htm,text/html"
            className="hidden"
            onChange={(e) => onPick(e.target.files)}
          />
        </label>
        <label className="rounded border px-3 py-1 cursor-pointer">
          选择文件夹
          <input
            type="file"
            className="hidden"
            webkitdirectory=""
            onChange={(e) => onPick(e.target.files)}
          />
        </label>
      </div>

      {picked.length > 0 && (
        <div className="flex flex-col gap-2">
          <div className="text-xs text-gray-500">共 {picked.length} 个文件</div>
          {htmlPaths.length === 0 ? (
            <div role="alert" className="text-red-600">未找到 HTML 文件，无法导入。</div>
          ) : (
            <label className="flex items-center gap-2">
              入口文件
              <select
                className="rounded border px-2 py-1"
                value={entry}
                onChange={(e) => setEntry(e.target.value)}
              >
                {htmlPaths.map((p) => (
                  <option key={p} value={p}>{p}</option>
                ))}
              </select>
            </label>
          )}
          <button
            className="w-fit rounded border px-3 py-1"
            disabled={busy || !entryValid}
            onClick={upload}
          >
            {busy ? '导入中…' : '导入并打开'}
          </button>
        </div>
      )}

      {error && <div role="alert" className="text-red-600">{error}</div>}
    </div>
  )
}
