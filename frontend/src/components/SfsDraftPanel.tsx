import { useEffect, useState } from 'react'
import { api } from '../api'
import type { SfsDraftOut, SfsSnapshotRef } from '../types'

interface Screen {
  id: string
  name: string
  objectIds: string[]
}

interface Props {
  pageId: string
  versionNum: number
  selectedIds: string[]
  screens: Screen[]
}

/**
 * Draft editing, read-only snapshots and restore for one SFS document tied to an HTML version.
 * Snapshots are immutable: the panel only reads them, it never overwrites one.
 */
export function SfsDraftPanel({ pageId, versionNum, selectedIds, screens }: Props) {
  const [screenId, setScreenId] = useState<string>('')
  const scopeObjectIds = screenId
    ? (screens.find((s) => s.id === screenId)?.objectIds ?? [])
    : selectedIds
  const [docId, setDocId] = useState('doc-1')
  const [title, setTitle] = useState('')
  const [body, setBody] = useState('')
  const [snapshots, setSnapshots] = useState<SfsSnapshotRef[]>([])
  const [viewing, setViewing] = useState<{ number: number; draft: SfsDraftOut } | null>(null)
  const [message, setMessage] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loaded, setLoaded] = useState(false)

  async function refreshSnapshots(id: string) {
    setSnapshots(await api.listSfsSnapshots(pageId, versionNum, id))
  }

  async function restore(id: string) {
    try {
      const draft = await api.getSfsDraft(pageId, versionNum, id)
      setTitle(draft.title)
      setBody(draft.body_md)
      await refreshSnapshots(id)
      setLoaded(true)
      setError(null)
    } catch (e) {
      setLoaded(false)
      setSnapshots([])
      setError(e instanceof Error && e.message !== '草稿不存在' ? e.message : null)
    }
  }

  useEffect(() => {
    void restore(docId)
    // restore is intentionally keyed on the document id only
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [docId, pageId, versionNum])

  async function fillSkeleton() {
    try {
      const out = await api.buildSfsSkeleton(pageId, versionNum, scopeObjectIds)
      setBody(out.markdown)
      setMessage('骨架已填入正文，确认后再保存草稿')
      setError(null)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }

  async function save() {
    if (!title.trim()) {
      setError('请填写 SFS 标题')
      return
    }
    try {
      await api.saveSfsDraft(pageId, versionNum, {
        doc_id: docId,
        scope_object_ids: scopeObjectIds,
        title: title.trim(),
        body_md: body,
      })
      setLoaded(true)
      setError(null)
      setMessage('草稿已保存')
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }

  async function snapshot() {
    try {
      const ref = await api.createSfsSnapshot(pageId, versionNum, docId)
      await refreshSnapshots(docId)
      setMessage(`已生成只读快照 #${ref.number}`)
      setError(null)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }

  async function view(number: number) {
    try {
      const rec = await api.getSfsSnapshot(pageId, versionNum, docId, number)
      setViewing({ number, draft: rec.draft })
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }

  return (
    <section className="flex flex-col gap-2 text-sm">
      <h3 className="font-semibold">SFS 草稿</h3>
      <div className="flex gap-2">
        <input
          className="w-28 rounded border px-2 py-1"
          value={docId}
          onChange={(e) => setDocId(e.target.value.trim())}
          aria-label="文档标识"
        />
        <input
          className="min-w-0 flex-1 rounded border px-2 py-1"
          placeholder="SFS 标题"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
        />
      </div>
      <label className="flex items-center gap-2 text-xs">
        界面
        <select
          className="min-w-0 flex-1 rounded border px-2 py-1"
          value={screenId}
          onChange={(e) => setScreenId(e.target.value)}
        >
          <option value="">当前勾选的元素</option>
          {screens.map((s) => (
            <option key={s.id} value={s.id}>{s.name}（{s.objectIds.length} 个元素）</option>
          ))}
        </select>
      </label>
      {screens.length === 0 && (
        <div className="text-xs text-gray-500">还没有绑定元素的界面。先在预览中选择元素并绑定到当前界面。</div>
      )}
      <div className="text-xs text-gray-500">范围：{scopeObjectIds.length} 个元素对象</div>
      <textarea
        className="h-40 rounded border px-2 py-1 font-mono text-xs"
        placeholder="按界面和逻辑链路编写正文（Markdown）"
        value={body}
        onChange={(e) => setBody(e.target.value)}
      />
      <div className="flex gap-2">
        <button className="rounded border px-2 py-1" onClick={fillSkeleton} disabled={scopeObjectIds.length === 0}>
          从选中元素生成骨架
        </button>
        <button className="rounded border px-2 py-1" onClick={save}>保存草稿</button>
        <button className="rounded border px-2 py-1" onClick={snapshot} disabled={!loaded}>生成只读快照</button>
      </div>
      {message && <div className="text-green-700">{message}</div>}
      {error && <div role="alert" className="text-red-600">{error}</div>}

      <div>
        <div className="font-semibold">快照（{snapshots.length}）</div>
        <ul className="flex flex-col gap-1">
          {snapshots.map((s) => (
            <li key={s.number} className="flex items-center justify-between rounded border px-2 py-1">
              <span>#{s.number}</span>
              <code className="text-xs">{s.sha256.slice(0, 10)}</code>
              <button className="rounded border px-2 py-0.5 text-xs" onClick={() => view(s.number)}>查看</button>
            </li>
          ))}
        </ul>
      </div>

      {viewing && (
        <div className="rounded border bg-gray-50 p-2">
          <div className="mb-1 font-semibold">快照 #{viewing.number}（只读）</div>
          <div>{viewing.draft.title}</div>
          <pre className="whitespace-pre-wrap text-xs">{viewing.draft.body_md}</pre>
          <button className="rounded border px-2 py-0.5 text-xs" onClick={() => setViewing(null)}>关闭</button>
        </div>
      )}
    </section>
  )
}
