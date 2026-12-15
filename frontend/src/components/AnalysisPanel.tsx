import { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import type { HtmlAnalysisSnapshot } from '../types'
import { collectCandidates } from '../utils/elementKey'

interface Props {
  pageId: string
  versionNum: number
  getDocument?: () => Document | null
  onLockCandidate?: (c: { key: string; label: string; action: string }) => void
}

const POLL_MS = 1000

/**
 * Starts a static analysis of one HTML version, shows phase progress and findings,
 * and lets the user answer pending decision points. Events are fetched incrementally by sequence number.
 */
export function AnalysisPanel({ pageId, versionNum, getDocument, onLockCandidate }: Props) {
  const [job, setJob] = useState<HtmlAnalysisSnapshot | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const seqRef = useRef(0)
  const jobRef = useRef<HtmlAnalysisSnapshot | null>(null)

  useEffect(() => {
    jobRef.current = job
  }, [job])

  const jobId = job?.job_id ?? null
  const finished = job ? job.phases.every((p) => p.status === 'done' || p.status === 'failed') : true

  useEffect(() => {
    if (!jobId || finished) return
    const timer = window.setInterval(async () => {
      try {
        const next = await api.pollHtmlAnalysis(pageId, versionNum, jobId, seqRef.current)
        seqRef.current = next.events.length ? next.events[next.events.length - 1].seq : seqRef.current
        setJob((prev) => {
          if (!prev) return next
          // merge incremental events into the previous snapshot; take the rest from the latest state
          const merged = [...prev.events, ...next.events.filter((e) => !prev.events.some((p) => p.seq === e.seq))]
          return { ...next, events: merged }
        })
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e))
      }
    }, POLL_MS)
    return () => window.clearInterval(timer)
  }, [jobId, finished, pageId, versionNum])

  async function start() {
    setBusy(true)
    setError(null)
    seqRef.current = 0
    try {
      const started = await api.startHtmlAnalysis(pageId, versionNum)
      const doc = getDocument?.() ?? null
      const snap = doc
        ? await api.reportHtmlCandidates(pageId, versionNum, started.job_id, collectCandidates(doc))
        : started
      setJob(snap)
      seqRef.current = snap.events.length ? snap.events[snap.events.length - 1].seq : 0
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  async function answer(decisionId: string, value: string) {
    if (!job) return
    try {
      const next = await api.answerHtmlDecision(pageId, versionNum, job.job_id, decisionId, value)
      setJob({ ...next, events: [...job.events, ...next.events.filter((e) => !job.events.some((p) => p.seq === e.seq))] })
      seqRef.current = next.events.length ? next.events[next.events.length - 1].seq : seqRef.current
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }

  const pending = job?.decisions.filter((d) => d.answer === null) ?? []
  const answered = job?.decisions.filter((d) => d.answer !== null) ?? []

  return (
    <section className="flex flex-col gap-2 text-sm">
      <div className="flex items-center justify-between">
        <h3 className="font-semibold">后台分析</h3>
        <button className="rounded border px-2 py-1" onClick={start} disabled={busy}>
          {job ? '重新分析' : '开始分析'}
        </button>
      </div>

      {job && (
        <ol className="flex flex-col gap-1" aria-label="分析阶段">
          {job.phases.map((p) => (
            <li key={p.name} className="flex items-center justify-between rounded border px-2 py-1">
              <span>{p.name}</span>
              <span className="text-xs text-gray-600" data-status={p.status}>{p.status}</span>
            </li>
          ))}
        </ol>
      )}

      {job && job.candidates.length > 0 && (
        <div>
          <div className="font-semibold">候选元素（{job.candidates.length}）</div>
          <ul className="flex flex-col gap-1 text-xs">
            {job.candidates.map((c) => (
              <li key={c.key} className="flex items-center justify-between gap-2 rounded border px-2 py-1">
                <span className="min-w-0 truncate">{c.label}</span>
                {onLockCandidate && (
                  <button className="rounded border px-2 py-0.5" onClick={() => onLockCandidate(c)}>绑定</button>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}

      {job && Object.keys(job.findings).length > 0 && (
        <div>
          <div className="font-semibold">识别结果</div>
          <ul className="list-disc pl-5 text-xs">
            {Object.entries(job.findings).flatMap(([phase, items]) =>
              items.map((item, i) => <li key={`${phase}-${i}`}>{item}</li>),
            )}
          </ul>
        </div>
      )}

      {pending.length > 0 && (
        <div className="flex flex-col gap-2">
          <div className="font-semibold">待确认（{pending.length}）</div>
          {pending.map((d) => (
            <div key={d.decision_id} className="rounded border p-2">
              <div className="mb-1">{d.question}</div>
              <div className="flex flex-wrap gap-1">
                {d.options.map((opt) => (
                  <button key={opt} className="rounded border px-2 py-0.5 text-xs" onClick={() => answer(d.decision_id, opt)}>
                    {opt}
                  </button>
                ))}
              </div>
            </div>
          ))}
        </div>
      )}

      {answered.length > 0 && (
        <div>
          <div className="font-semibold">已确认（{answered.length}）</div>
          <ul className="flex flex-col gap-1 text-xs">
            {answered.map((d) => (
              <li key={d.decision_id}>{d.question} → <span data-testid="decision-answer">{d.answer}</span></li>
            ))}
          </ul>
        </div>
      )}

      {error && <div role="alert" className="text-red-600">{error}</div>}
    </section>
  )
}
