import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../api'
import type { HtmlStateGraph, HtmlStateSnapshot, HtmlElementObject } from '../types'
import { elementKey, elementLabel } from '../utils/elementKey'
import { SfsDraftPanel } from './SfsDraftPanel'
import { showLegacySfs } from '../documentFeatures'
import { AnalysisPanel } from './AnalysisPanel'
import { v6Signature, type V6ScreenInput } from '../utils/v6Signature'

interface Props {
  pageId: string
  versionNum: number
  entry: string
}

interface Picked {
  key: string
  label: string
  action: string
}

// v6 declares `const state` at top level; const bindings are not window properties,
// so the value is read through the frame's own evaluation.
function readV6State(win: Window): V6ScreenInput | null {
  try {
    const fn = (win as Window & { eval: (code: string) => unknown }).eval
    const raw = fn('typeof state === "object" && state !== null ? state : null')
    return raw && typeof raw === 'object' ? (raw as V6ScreenInput) : null
  } catch {
    return null
  }
}

export function HtmlStudio({ pageId, versionNum, entry }: Props) {
  const frameRef = useRef<HTMLIFrameElement | null>(null)
  const [graph, setGraph] = useState<HtmlStateGraph | null>(null)
  const [stateId, setStateId] = useState<string>('')
  const [stateName, setStateName] = useState('')
  const [picking, setPicking] = useState(false)
  const [picked, setPicked] = useState<Picked | null>(null)
  const [error, setError] = useState<string | null>(null)
  const src = api.htmlVersionFileUrl(pageId, versionNum, entry)

  const reload = useCallback(async () => {
    try {
      setGraph(await api.getHtmlStates(pageId, versionNum))
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }, [pageId, versionNum])

  useEffect(() => {
    void reload()
  }, [reload])

  const currentStates: HtmlStateSnapshot[] = graph?.states ?? []
  const currentObjects: HtmlElementObject[] = graph?.objects.filter((o) => o.state_id === stateId) ?? []
  const boundScreens = (graph?.states ?? [])
    .map((st) => ({
      id: st.state_id,
      name: st.name,
      objectIds: (graph?.objects ?? []).filter((o) => o.state_id === st.state_id).map((o) => o.object_id),
    }))
    .filter((s) => s.objectIds.length > 0)
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set())

  const [autoRecord, setAutoRecord] = useState(false)
  const [autoSupported, setAutoSupported] = useState<boolean | null>(null)
  const lastSigRef = useRef<string | null>(null)
  const autoRecordRef = useRef(false)
  useEffect(() => {
    autoRecordRef.current = autoRecord
  }, [autoRecord])

  const frameTimerRef = useRef<number | null>(null)
  useEffect(() => () => {
    if (frameTimerRef.current !== null) window.clearInterval(frameTimerRef.current)
  }, [])

  const pickingRef = useRef(false)
  useEffect(() => {
    pickingRef.current = picking
  }, [picking])

  const onFrameLoad = useCallback(() => {
    if (frameTimerRef.current !== null) window.clearInterval(frameTimerRef.current)
    lastSigRef.current = null
    const win = frameRef.current?.contentWindow as (Window & { state?: unknown }) | null
    const doc = frameRef.current?.contentDocument
    if (!doc || !win) return
    setAutoSupported(readV6State(win) !== null)
    const timer = window.setInterval(() => {
      const st = readV6State(win)
      if (!st || !autoRecordRef.current) return
      const sig = v6Signature(st)
      if (sig === lastSigRef.current) return
      lastSigRef.current = sig
      void recordSignature(sig)
    }, 500)
    frameTimerRef.current = timer
    doc.addEventListener(
      'click',
      (event) => {
        if (!pickingRef.current) return
        const target = event.target as Element | null
        if (!target) return
        event.preventDefault()
        event.stopPropagation()
        const node = target.closest('button, [data-action], input, select, textarea, a') ?? target
        setPicked({
          key: elementKey(node),
          label: elementLabel(node),
          action: node.getAttribute('data-action') ?? '',
        })
      },
      true,
    )
  }, [])

  async function recordSignature(sig: string) {
    const name = `自动记录 · ${sig}`
    try {
      const out = await api.addHtmlState(pageId, versionNum, {
        state_id: `a-${Date.now().toString(36)}`,
        name,
        parent_state_id: stateId || null,
        screen_signature: sig,
      })
      setGraph(out.graph)
      setStateId(out.state_id)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }

  async function addState() {
    if (!stateName.trim()) return
    const id = `s${currentStates.length + 1}-${Date.now().toString(36)}`
    try {
      const out = await api.addHtmlState(pageId, versionNum, {
        state_id: id,
        name: stateName.trim(),
        parent_state_id: stateId || null,
      })
      setGraph(out.graph)
      setStateId(out.state_id)
      setStateName('')
      setError(null)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }

  async function lockPicked() {
    if (!picked || !stateId) return
    try {
      await api.lockHtmlElement(pageId, versionNum, {
        object_id: `o-${stateId}-${Math.random().toString(36).slice(2, 8)}`,
        state_id: stateId,
        state_element_key: picked.key,
        label: picked.label,
        semantic: picked.action ? { 'data-action': picked.action } : {},
      })
      setPicked(null)
      await reload()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }

  return (
    <div className="flex h-full w-full gap-3 p-3 text-sm">
      <div className="flex min-w-0 flex-1 flex-col gap-2">
        <div className="flex items-center gap-2">
          <span>界面</span>
          <select
            className="rounded border px-2 py-1"
            value={stateId}
            onChange={(e) => {
              setStateId(e.target.value)
              setSelectedIds(new Set())
            }}
          >
            <option value="">未选择界面</option>
            {currentStates.map((s) => (
              <option key={s.state_id} value={s.state_id}>
                {s.name}
              </option>
            ))}
          </select>
          <input
            className="rounded border px-2 py-1"
            placeholder="界面名称，如：规则配置"
            value={stateName}
            onChange={(e) => setStateName(e.target.value)}
          />
          <button className="rounded border px-2 py-1" onClick={addState}>
            新增界面
          </button>
          <button
            className="rounded border px-2 py-1"
            aria-pressed={autoRecord}
            disabled={autoSupported === false}
            onClick={() => setAutoRecord((v) => !v)}
            title={autoSupported === false ? '此页面不支持自动记录' : '随界面变化自动登记界面'}
          >
            {autoRecord ? '停止自动记录' : '自动记录状态'}
          </button>
          <button
            className="rounded border px-2 py-1"
            aria-pressed={picking}
            disabled={!stateId}
            onClick={() => setPicking((v) => !v)}
          >
            {picking ? '退出选择' : '选择元素'}
          </button>
        </div>
        <iframe
          ref={frameRef}
          title="HTML 原型预览"
          src={src}
          sandbox="allow-scripts allow-forms allow-same-origin"
          onLoad={onFrameLoad}
          className="min-h-0 flex-1 rounded border bg-white"
        />
        {error && <div role="alert" className="text-red-600">{error}</div>}
      </div>

      <aside className="flex w-80 shrink-0 flex-col gap-3 overflow-auto">
        <section>
          <h3 className="font-semibold">待绑定元素</h3>
          {picked ? (
            <div className="flex flex-col gap-1 rounded border p-2">
              <div>{picked.label}</div>
              <code className="break-all text-xs">{picked.key}</code>
              <button className="rounded border px-2 py-1" onClick={lockPicked} disabled={!stateId}>
                绑定到当前界面
              </button>
            </div>
          ) : (
            <div className="text-gray-500">{picking ? '点击预览中的元素' : '开启“选择元素”后点击预览中的元素'}</div>
          )}
        </section>
        <section>
          <h3 className="font-semibold">当前界面的元素（{currentObjects.length}）</h3>
          <ul className="flex flex-col gap-1">
            {currentObjects.map((o) => (
              <li key={o.object_id} className="flex items-start gap-2 rounded border p-1">
                <input
                  type="checkbox"
                  className="mt-1"
                  aria-label={`选中 ${o.label}`}
                  checked={selectedIds.has(o.object_id)}
                  onChange={(e) =>
                    setSelectedIds((prev) => {
                      const next = new Set(prev)
                      if (e.target.checked) next.add(o.object_id)
                      else next.delete(o.object_id)
                      return next
                    })
                  }
                />
                <div className="min-w-0">
                  <div>{o.label}</div>
                  <code className="break-all text-xs">{o.state_element_key}</code>
                </div>
              </li>
            ))}
          </ul>
        </section>
        <AnalysisPanel
          pageId={pageId}
          versionNum={versionNum}
          getDocument={() => frameRef.current?.contentDocument ?? null}
          onLockCandidate={(c) => setPicked({ key: c.key, label: c.label, action: c.action })}
        />
        {showLegacySfs && <SfsDraftPanel
          pageId={pageId}
          versionNum={versionNum}
          selectedIds={[...selectedIds]}
          screens={boundScreens}
        />}
      </aside>
    </div>
  )
}
