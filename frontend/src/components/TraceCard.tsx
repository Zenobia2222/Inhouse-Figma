import React, { useState } from 'react'
import {
  Brain,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  FileCode2,
  FileSearch,
  Layers,
  Loader2,
  ShieldAlert,
  ShieldCheck,
} from 'lucide-react'
import type { StandardTraceEvent, TraceStyle } from '../types'

const CARD_META = {
  thinking: {
    label: '思考规划',
    shortCode: 'PLAN',
    icon: Brain,
    bgVar: 'var(--pf-trace-think-bg)',
    borderVar: 'var(--pf-trace-think-border)',
    textVar: 'var(--pf-trace-think-text)',
  },
  read: {
    label: '读取素材',
    shortCode: 'READ',
    icon: FileSearch,
    bgVar: 'var(--pf-trace-read-bg)',
    borderVar: 'var(--pf-trace-read-border)',
    textVar: 'var(--pf-trace-read-text)',
  },
  edit: {
    label: '编写修改',
    shortCode: 'EDIT',
    icon: FileCode2,
    bgVar: 'var(--pf-trace-edit-bg)',
    borderVar: 'var(--pf-trace-edit-border)',
    textVar: 'var(--pf-trace-edit-text)',
  },
  validate: {
    label: '校验落盘',
    shortCode: 'PASS',
    icon: ShieldCheck,
    bgVar: 'var(--pf-trace-val-bg)',
    borderVar: 'var(--pf-trace-val-border)',
    textVar: 'var(--pf-trace-val-text)',
  },
} as const

function formatDuration(ms: number): string {
  if (!ms || ms <= 0) return ''
  if (ms < 1000) return `${ms}ms`
  return `${(ms / 1000).toFixed(1)}s`
}

/* ============================================================================
   1. Individual Trace Row (used inside Stepper / Log-Table / Summary-Pill)
   ============================================================================ */
interface TraceRowProps {
  event: StandardTraceEvent
  variant: 'stepper' | 'log-table' | 'minimal'
  isLast?: boolean
}

const TraceRow: React.FC<TraceRowProps> = ({ event, variant, isLast }) => {
  const [expanded, setExpanded] = useState(event.status === 'error')
  const meta = CARD_META[event.card_type] || CARD_META.thinking
  const hasDetail = Boolean(event.detail && event.detail.trim())
  const isError = event.status === 'error'

  if (variant === 'log-table') {
    return (
      <div
        className="border-b last:border-b-0"
        style={{
          borderColor: 'var(--pf-divider)',
          backgroundColor: isError ? 'var(--pf-danger-bg)' : 'transparent',
        }}
      >
        <button
          type="button"
          onClick={() => hasDetail && setExpanded((v) => !v)}
          className={`w-full px-2 py-1.5 flex items-center gap-2 text-left transition ${
            hasDetail ? 'cursor-pointer hover:opacity-90' : 'cursor-default'
          }`}
        >
          <span
            className="w-1.5 h-1.5 rounded-full shrink-0"
            style={{
              backgroundColor: isError
                ? 'var(--pf-danger-text)'
                : event.status === 'running'
                  ? 'var(--pf-accent)'
                  : 'var(--pf-success-text)',
            }}
          />
          <span
            className="text-[9px] font-mono font-semibold px-1 py-0.5 rounded-[2px] border shrink-0 leading-none"
            style={{
              backgroundColor: isError ? 'var(--pf-danger-bg)' : meta.bgVar,
              borderColor: isError ? 'var(--pf-danger-border)' : meta.borderVar,
              color: isError ? 'var(--pf-danger-text)' : meta.textVar,
            }}
          >
            {meta.shortCode}
          </span>
          <span
            className="text-[11px] font-mono truncate flex-1"
            style={{ color: isError ? 'var(--pf-danger-text)' : 'var(--pf-text)' }}
          >
            {event.title}
          </span>
          <span className="text-[10px] font-mono tabular-nums shrink-0" style={{ color: 'var(--pf-text-muted)' }}>
            {formatDuration(event.duration_ms)}
          </span>
          {hasDetail && (
            <span className="shrink-0" style={{ color: 'var(--pf-text-muted)' }}>
              {expanded ? <ChevronDown className="w-3 h-3" /> : <ChevronRight className="w-3 h-3" />}
            </span>
          )}
        </button>
        {expanded && hasDetail && (
          <div className="px-2 pb-2">
            <pre className="pf-code text-[10px] leading-relaxed font-mono whitespace-pre-wrap break-words max-h-48 overflow-y-auto p-2 rounded-[2px]">
              {event.detail}
            </pre>
          </div>
        )}
      </div>
    )
  }

  if (variant === 'stepper') {
    return (
      <div className="relative pl-5 pb-2 last:pb-0">
        {/* Vertical Hairline Rail */}
        {!isLast && (
          <span
            className="absolute left-[6px] top-4 bottom-0 w-px"
            style={{ backgroundColor: 'var(--pf-border)' }}
          />
        )}
        {/* Step Node Dot */}
        <span
          className="absolute left-[3px] top-[6px] w-[7px] h-[7px] rounded-full border"
          style={{
            backgroundColor: isError
              ? 'var(--pf-danger-text)'
              : event.status === 'running'
                ? 'var(--pf-accent)'
                : event.card_type === 'validate'
                  ? 'var(--pf-success-text)'
                  : 'var(--pf-bg-panel)',
            borderColor: isError
              ? 'var(--pf-danger-text)'
              : event.card_type === 'edit'
                ? 'var(--pf-accent)'
                : 'var(--pf-border-strong)',
          }}
        />
        <button
          type="button"
          onClick={() => hasDetail && setExpanded((v) => !v)}
          className={`w-full flex items-center gap-2 text-left py-0.5 rounded transition ${
            hasDetail ? 'cursor-pointer hover:opacity-80' : 'cursor-default'
          }`}
        >
          <span
            className="text-[11px] font-medium shrink-0"
            style={{ color: isError ? 'var(--pf-danger-text)' : meta.textVar }}
          >
            {meta.label}
          </span>
          <span
            className="text-[11px] truncate flex-1"
            style={{ color: isError ? 'var(--pf-danger-text)' : 'var(--pf-text-secondary)' }}
          >
            {event.title}
          </span>
          <span className="text-[10px] font-mono tabular-nums shrink-0" style={{ color: 'var(--pf-text-muted)' }}>
            {formatDuration(event.duration_ms)}
          </span>
          {hasDetail && (
            <span className="shrink-0" style={{ color: 'var(--pf-text-muted)' }}>
              {expanded ? <ChevronDown className="w-3 h-3" /> : <ChevronRight className="w-3 h-3" />}
            </span>
          )}
        </button>
        {expanded && hasDetail && (
          <pre className="pf-code mt-1.5 text-[11px] leading-relaxed font-mono whitespace-pre-wrap break-words max-h-48 overflow-y-auto p-2.5">
            {event.detail}
          </pre>
        )}
      </div>
    )
  }

  // Minimal flat row inside collapsible summary pill or editorial group
  const Icon = isError ? ShieldAlert : meta.icon
  return (
    <div className="py-1">
      <button
        type="button"
        onClick={() => hasDetail && setExpanded((v) => !v)}
        className={`w-full flex items-center gap-2 text-left text-xs ${
          hasDetail ? 'cursor-pointer hover:opacity-80' : 'cursor-default'
        }`}
      >
        {event.status === 'running' ? (
          <Loader2 className="w-3 h-3 animate-spin shrink-0" style={{ color: meta.textVar }} />
        ) : (
          <Icon className="w-3 h-3 shrink-0" style={{ color: isError ? 'var(--pf-danger-text)' : meta.textVar }} />
        )}
        <span className="text-[11px] truncate flex-1" style={{ color: isError ? 'var(--pf-danger-text)' : 'var(--pf-text)' }}>
          {event.title}
        </span>
        <span className="text-[10px] font-mono tabular-nums shrink-0" style={{ color: 'var(--pf-text-muted)' }}>
          {formatDuration(event.duration_ms)}
        </span>
        {hasDetail && (
          <span className="shrink-0" style={{ color: 'var(--pf-text-muted)' }}>
            {expanded ? <ChevronDown className="w-3 h-3" /> : <ChevronRight className="w-3 h-3" />}
          </span>
        )}
      </button>
      {expanded && hasDetail && (
        <pre className="pf-code mt-1.5 text-[11px] leading-relaxed font-mono whitespace-pre-wrap break-words max-h-48 overflow-y-auto p-2.5">
          {event.detail}
        </pre>
      )}
    </div>
  )
}

/* ============================================================================
   2. TraceStream — Adapts Presentation Completely to Active Shell Archetype
   ============================================================================ */
interface TraceStreamProps {
  runId: string
  events: StandardTraceEvent[]
  isRunning: boolean
  runStatus?: string
  elapsedSec: number
  traceStyle: TraceStyle
}

export const TraceStream: React.FC<TraceStreamProps> = ({
  runId,
  events,
  isRunning,
  runStatus,
  elapsedSec,
  traceStyle,
}) => {
  const [summaryExpanded, setSummaryExpanded] = useState(false)

  const visibleEvents = events.filter((ev, idx, arr) => {
    if (ev.status !== 'running') return true
    if (!isRunning) return false
    return idx === arr.length - 1
  })

  if (visibleEvents.length === 0 && isRunning) {
    return (
      <div className="text-[11px] px-2 py-1.5 flex items-center gap-2" style={{ color: 'var(--pf-text-muted)' }}>
        <Loader2 className="w-3 h-3 animate-spin" style={{ color: 'var(--pf-accent)' }} />
        正在同步基线与图元快照，等待流式输出...
      </div>
    )
  }

  if (visibleEvents.length === 0) return null

  const editCount = visibleEvents.filter((e) => e.card_type === 'edit').length
  const readCount = visibleEvents.filter((e) => e.card_type === 'read').length
  const hasErr = visibleEvents.some((e) => e.status === 'error')
  const showErrSummary = hasErr && runStatus !== 'success'
  const eventMaxSec = Math.round(
    visibleEvents.reduce((mx, e) => Math.max(mx, e.duration_ms > 0 ? e.duration_ms : 0), 0) / 1000,
  )
  const displayElapsedSec = elapsedSec > 0 ? elapsedSec : eventMaxSec

  // Style A: Figma UI3 Collapsible Summary Pill (default collapsed when finished!)
  if (traceStyle === 'summary-pill') {
    const open = isRunning || showErrSummary || summaryExpanded
    const latest = visibleEvents[visibleEvents.length - 1]
    const stage = !showErrSummary && latest?.rsi_stage
    return (
      <div className="space-y-1.5">
        <button
          type="button"
          onClick={() => setSummaryExpanded((v) => !v)}
          className="pf-btn w-full px-3 py-2 flex items-center justify-between gap-2 text-left cursor-pointer"
          style={{ borderRadius: '9999px' }}
        >
          <div className="flex items-center gap-2 min-w-0">
            {isRunning ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" style={{ color: 'var(--pf-accent)' }} />
            ) : showErrSummary ? (
              <ShieldAlert className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--pf-danger-text)' }} />
            ) : (
              <CheckCircle2 className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--pf-success-text)' }} />
            )}
            <span className="text-[11px] font-medium truncate" style={{ color: 'var(--pf-text)' }}>
              {stage || (isRunning
                ? `执行中 · 第 ${visibleEvents.length} 步`
                : `已完成 ${visibleEvents.length} 步（读 ${readCount} · 改 ${editCount}）`)}
            </span>
          </div>
          <div className="flex items-center gap-1.5 shrink-0 text-[10px] font-mono" style={{ color: 'var(--pf-text-muted)' }}>
            <span>{displayElapsedSec}s</span>
            {open ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
          </div>
        </button>

        {open && (
          <div
            className="px-3 py-2 rounded-xl border divide-y"
            style={{
              backgroundColor: 'var(--pf-bg-subtle)',
              borderColor: 'var(--pf-border)',
            }}
          >
            {visibleEvents.map((ev) => (
              <TraceRow key={`${runId}-${ev.seq}`} event={ev} variant="minimal" />
            ))}
          </div>
        )}
      </div>
    )
  }

  // Style B: Vercel v0 / Linear Vertical Hairline Timeline Stepper (zero nested boxes)
  if (traceStyle === 'stepper') {
    const showAll = isRunning || showErrSummary || summaryExpanded || visibleEvents.length <= 5
    const slice = showAll ? visibleEvents : visibleEvents.slice(-4)
    return (
      <div className="pt-1">
        {!showAll && (
          <button
            type="button"
            onClick={() => setSummaryExpanded(true)}
            className="mb-2 text-[11px] font-medium flex items-center gap-1 cursor-pointer"
            style={{ color: 'var(--pf-accent-text)' }}
          >
            <Layers className="w-3 h-3" />
            展开全部 {visibleEvents.length} 步执行轨迹
          </button>
        )}
        <div>
          {slice.map((ev, idx) => (
            <TraceRow
              key={`${runId}-${ev.seq}`}
              event={ev}
              variant="stepper"
              isLast={idx === slice.length - 1}
            />
          ))}
        </div>
        {summaryExpanded && visibleEvents.length > 5 && (
          <button
            type="button"
            onClick={() => setSummaryExpanded(false)}
            className="mt-1.5 text-[10px] cursor-pointer"
            style={{ color: 'var(--pf-text-muted)' }}
          >
            收起历史步骤
          </button>
        )}
      </div>
    )
  }

  // Style C: Siemens iX High-Density Monospace Instrument Log Table
  if (traceStyle === 'log-table') {
    return (
      <div
        className="border rounded-[3px] overflow-hidden"
        style={{ backgroundColor: 'var(--pf-bg-subtle)', borderColor: 'var(--pf-border)' }}
      >
        <div
          className="px-2 py-1 border-b flex items-center justify-between text-[9px] font-mono uppercase tracking-wider"
          style={{
            backgroundColor: 'var(--pf-bg-panel)',
            borderColor: 'var(--pf-border)',
            color: 'var(--pf-text-muted)',
          }}
        >
          <span>EXECUTION TRACE · {visibleEvents.length} OPS</span>
          <span>ELAPSED {elapsedSec}S</span>
        </div>
        <div className="max-h-60 overflow-y-auto">
          {visibleEvents.map((ev) => (
            <TraceRow key={`${runId}-${ev.seq}`} event={ev} variant="log-table" />
          ))}
        </div>
      </div>
    )
  }

  // Style D: IBM Carbon Editorial Grouped Document Stream
  const open = isRunning || showErrSummary || summaryExpanded
  return (
    <div
      className="border-l-2 pl-3 py-0.5 space-y-1.5"
      style={{ borderColor: showErrSummary ? 'var(--pf-danger-text)' : 'var(--pf-accent)' }}
    >
      <button
        type="button"
        onClick={() => setSummaryExpanded((v) => !v)}
        className="w-full flex items-center justify-between text-left cursor-pointer"
      >
        <span className="text-[11px] font-medium" style={{ color: 'var(--pf-text-secondary)' }}>
          {isRunning
            ? `正在处理第 ${visibleEvents.length} 个步骤...`
            : `执行记录：共 ${visibleEvents.length} 步（读取 ${readCount} 次，修改 ${editCount} 次）`}
        </span>
        <span className="text-[10px] font-mono flex items-center gap-1" style={{ color: 'var(--pf-text-muted)' }}>
          {open ? '收起' : '详情'}
          {open ? <ChevronDown className="w-3 h-3" /> : <ChevronRight className="w-3 h-3" />}
        </span>
      </button>
      {open && (
        <div className="divide-y" style={{ borderColor: 'var(--pf-divider)' }}>
          {visibleEvents.map((ev) => (
            <TraceRow key={`${runId}-${ev.seq}`} event={ev} variant="minimal" />
          ))}
        </div>
      )}
    </div>
  )
}
