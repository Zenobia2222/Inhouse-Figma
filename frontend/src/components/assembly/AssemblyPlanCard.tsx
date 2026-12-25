import React, { useEffect, useMemo, useState } from 'react'
import {
  ArrowRight,
  CheckCircle2,
  Database,
  Layers,
  Loader2,
  MessageSquarePlus,
  Pencil,
  Sparkles,
} from 'lucide-react'
import type { AssemblyPlanOut, AssemblySourceSnapshot } from '../../types'

interface AssemblyPlanCardProps {
  plan: AssemblyPlanOut
  sessionRevision: number
  sources: AssemblySourceSnapshot[]
  confirming: boolean
  onRenameTitle: (planId: string, title: string) => Promise<void>
  onConfirm: (planId: string, pageName: string) => Promise<void>
  onContinueDiscuss: () => void
  onOpenConfirmedPage?: (pageId: string) => void
}

export const AssemblyPlanCard: React.FC<AssemblyPlanCardProps> = ({
  plan,
  sources,
  confirming,
  onRenameTitle,
  onConfirm,
  onContinueDiscuss,
  onOpenConfirmedPage,
}) => {
  const [titleDraft, setTitleDraft] = useState(plan.plan.title)
  const [editingTitle, setEditingTitle] = useState(false)
  const [savingTitle, setSavingTitle] = useState(false)

  useEffect(() => {
    setTitleDraft(plan.plan.title)
    setEditingTitle(false)
  }, [plan.id, plan.plan.title])

  const sourceMap = useMemo(() => {
    const map = new Map<string, AssemblySourceSnapshot>()
    for (const sp of plan.source_snapshots.length ? plan.source_snapshots : sources) {
      map.set(sp.source_instance_id, sp)
    }
    return map
  }, [plan.source_snapshots, sources])

  const formatSourceLabel = (instanceId: string) => {
    const sp = sourceMap.get(instanceId)
    return sp ? `${sp.name} (V${sp.version_num})` : instanceId
  }

  const isReady = plan.status === 'ready'
  const isConfirmed = plan.status === 'confirmed'
  const isSuperseded = plan.status === 'superseded' || plan.status === 'stale'

  const statusMeta = isConfirmed
    ? { label: '已确认生成', color: 'var(--pf-success-text, #16a34a)', bg: 'color-mix(in srgb, #16a34a 12%, transparent)' }
    : isSuperseded
      ? { label: plan.status === 'stale' ? '已过期' : '已被新方案替代', color: 'var(--pf-text-muted)', bg: 'var(--pf-bg-subtle)' }
      : { label: '待确认方案 · 只读', color: 'var(--pf-accent-text)', bg: 'color-mix(in srgb, var(--pf-accent) 14%, transparent)' }

  const handleSaveTitle = async () => {
    const trimmed = titleDraft.trim()
    if (!trimmed || trimmed === plan.plan.title) {
      setTitleDraft(plan.plan.title)
      setEditingTitle(false)
      return
    }
    setSavingTitle(true)
    try {
      await onRenameTitle(plan.id, trimmed)
      setEditingTitle(false)
    } finally {
      setSavingTitle(false)
    }
  }

  return (
    <div
      className={`rounded-xl border p-3.5 space-y-3 transition ${isSuperseded ? 'opacity-65' : ''}`}
      style={{
        borderColor: isReady ? 'var(--pf-accent)' : 'var(--pf-border-strong)',
        backgroundColor: 'var(--pf-bg-elevated)',
      }}
    >
      {/* Header */}
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 min-w-0">
          <Sparkles className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--pf-accent)' }} />
          <span className="text-[11px] font-semibold" style={{ color: 'var(--pf-text)' }}>
            装配确认卡片
          </span>
        </div>
        <span
          className="px-2 py-0.5 rounded-full text-[10px] font-medium shrink-0"
          style={{ color: statusMeta.color, backgroundColor: statusMeta.bg }}
        >
          {statusMeta.label}
        </span>
      </div>

      {/* Target Page Name */}
      <div
        className="rounded-lg border px-2.5 py-2 space-y-1"
        style={{ borderColor: 'var(--pf-divider)', backgroundColor: 'var(--pf-bg-subtle)' }}
      >
        <div className="text-[10px] font-medium" style={{ color: 'var(--pf-text-muted)' }}>
          将新建的跨页页面名称
        </div>
        {editingTitle && isReady ? (
          <div className="flex items-center gap-1.5">
            <input
              autoFocus
              value={titleDraft}
              onChange={(e) => setTitleDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') handleSaveTitle()
                if (e.key === 'Escape') {
                  setTitleDraft(plan.plan.title)
                  setEditingTitle(false)
                }
              }}
              maxLength={120}
              className="pf-input flex-1 min-w-0 px-2 py-1 text-xs"
            />
            <button
              type="button"
              disabled={savingTitle}
              onClick={handleSaveTitle}
              className="pf-btn-primary px-2 py-1 text-[11px] cursor-pointer disabled:opacity-40"
            >
              {savingTitle ? '保存中' : '保存'}
            </button>
          </div>
        ) : (
          <div className="flex items-center justify-between gap-2">
            <span className="text-xs font-semibold truncate" style={{ color: 'var(--pf-text)' }}>
              {titleDraft}
            </span>
            {isReady && (
              <button
                type="button"
                onClick={() => setEditingTitle(true)}
                className="pf-btn-ghost p-1 text-[10px] inline-flex items-center gap-1 cursor-pointer shrink-0"
                title="修改新页面名称"
              >
                <Pencil className="w-3 h-3" />
                <span>改名</span>
              </button>
            )}
          </div>
        )}
      </div>

      {/* Entry & Shell */}
      <div className="grid grid-cols-2 gap-2 text-[11px]">
        <div
          className="rounded-lg border px-2.5 py-1.5"
          style={{ borderColor: 'var(--pf-divider)', backgroundColor: 'var(--pf-bg-panel)' }}
        >
          <div className="text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>默认入口页</div>
          <div className="font-medium truncate mt-0.5" style={{ color: 'var(--pf-text)' }}>
            {formatSourceLabel(plan.plan.entry_source)}
          </div>
        </div>
        <div
          className="rounded-lg border px-2.5 py-1.5"
          style={{ borderColor: 'var(--pf-divider)', backgroundColor: 'var(--pf-bg-panel)' }}
        >
          <div className="text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>外壳策略</div>
          <div className="font-medium truncate mt-0.5" style={{ color: 'var(--pf-text)' }}>
            {plan.plan.shell_strategy || '单一宿主外壳'}
          </div>
        </div>
      </div>

      {/* Connections */}
      {plan.plan.connections.length > 0 && (
        <div className="space-y-1.5">
          <div className="flex items-center gap-1 text-[10px] font-medium" style={{ color: 'var(--pf-text-muted)' }}>
            <Layers className="w-3 h-3" />
            <span>跨页跳转与交互清单 ({plan.plan.connections.length})</span>
          </div>
          <div className="space-y-1">
            {plan.plan.connections.map((conn, idx) => {
              const fromPage = sourceMap.get(conn.trigger.source_instance_id)?.name || conn.trigger.source_instance_id
              const toPage = sourceMap.get(conn.target.source_instance_id)?.name || conn.target.source_instance_id
              const fromCtrl = conn.trigger.label || conn.trigger.pf_id || '页面触发'
              const toCtrl = conn.target.label || conn.target.pf_id
              return (
                <div
                  key={idx}
                  className="rounded-md border px-2 py-1.5 text-[11px] flex flex-wrap items-center gap-1.5"
                  style={{ borderColor: 'var(--pf-divider)', backgroundColor: 'var(--pf-bg-panel)' }}
                >
                  <span className="font-medium" style={{ color: 'var(--pf-text)' }}>
                    {fromPage} · {fromCtrl}
                  </span>
                  <ArrowRight className="w-3 h-3 shrink-0" style={{ color: 'var(--pf-accent)' }} />
                  <span
                    className="px-1.5 py-0.2 rounded text-[10px] font-mono"
                    style={{ backgroundColor: 'var(--pf-bg-subtle)', color: 'var(--pf-accent-text)' }}
                  >
                    {conn.action}
                  </span>
                  <ArrowRight className="w-3 h-3 shrink-0" style={{ color: 'var(--pf-text-muted)' }} />
                  <span className="font-medium" style={{ color: 'var(--pf-text)' }}>
                    {toPage}
                    {toCtrl ? ` · ${toCtrl}` : ''}
                  </span>
                </div>
              )
            })}
          </div>
        </div>
      )}

      {/* Shared State */}
      {plan.plan.shared_state.length > 0 && (
        <div className="space-y-1">
          <div className="flex items-center gap-1 text-[10px] font-medium" style={{ color: 'var(--pf-text-muted)' }}>
            <Database className="w-3 h-3" />
            <span>共享状态 ({plan.plan.shared_state.length})</span>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {plan.plan.shared_state.map((st, idx) => (
              <span
                key={idx}
                title={st.description}
                className="px-2 py-0.5 rounded-md border text-[10px] font-mono"
                style={{
                  borderColor: 'var(--pf-border)',
                  backgroundColor: 'var(--pf-bg-subtle)',
                  color: 'var(--pf-text-secondary)',
                }}
              >
                {st.key}
                {st.description ? ` · ${st.description}` : ''}
              </span>
            ))}
          </div>
        </div>
      )}

      {/* Assumptions */}
      {plan.plan.assumptions.length > 0 && (
        <div className="space-y-1">
          <div className="text-[10px] font-medium" style={{ color: 'var(--pf-text-muted)' }}>
            默认假设（如需调整请继续对话）
          </div>
          <ul className="list-disc pl-4 space-y-0.5 text-[11px]" style={{ color: 'var(--pf-text-secondary)' }}>
            {plan.plan.assumptions.map((a, idx) => (
              <li key={idx}>{a}</li>
            ))}
          </ul>
        </div>
      )}

      {/* Actions */}
      <div className="flex items-center justify-end gap-2 pt-1 border-t" style={{ borderColor: 'var(--pf-divider)' }}>
        {isConfirmed && plan.target_page_id && onOpenConfirmedPage ? (
          <button
            type="button"
            onClick={() => onOpenConfirmedPage(plan.target_page_id!)}
            className="pf-btn-accent-soft px-3 py-1.5 rounded-lg text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer"
          >
            <CheckCircle2 className="w-3.5 h-3.5" />
            <span>打开已生成页面</span>
          </button>
        ) : isReady ? (
          <>
            <button
              type="button"
              disabled={confirming}
              onClick={onContinueDiscuss}
              className="pf-btn-ghost px-2.5 py-1.5 rounded-lg text-xs inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-40"
            >
              <MessageSquarePlus className="w-3.5 h-3.5" />
              <span>继续补充修改</span>
            </button>
            <button
              type="button"
              disabled={confirming || !titleDraft.trim()}
              onClick={() => onConfirm(plan.id, titleDraft.trim())}
              className="pf-btn-primary px-3.5 py-1.5 rounded-lg text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-40"
            >
              {confirming ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Sparkles className="w-3.5 h-3.5" />}
              <span>{confirming ? '正在创建新页面...' : '确认并生成新页面'}</span>
            </button>
          </>
        ) : null}
      </div>
    </div>
  )
}
