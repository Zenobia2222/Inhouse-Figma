import React, { useCallback, useEffect, useRef, useState } from 'react'
import { Loader2 } from 'lucide-react'
import { api, ApiError, subscribeAssemblyStream } from '../../api'
import type {
  AssemblyConfirmOut,
  AssemblyMessageOut,
  AssemblyPickedRef,
  AssemblyPlanOut,
  AssemblySessionOut,
  AssemblyStreamEvent,
  Project,
  ProjectPage,
  ViewportSpec,
} from '../../types'
import { AssemblyCanvas } from './AssemblyCanvas'
import { AssemblyChatPane } from './AssemblyChatPane'

interface AssemblyWorkbenchProps {
  project: Project
  viewport: ViewportSpec
  leftRatio: number
  onStartResizeSplit: () => void
  onToast: (message: string, tone?: 'info' | 'success' | 'error') => void
  onConfirmedNewPage: (res: AssemblyConfirmOut) => Promise<void>
  onOpenPage: (pageId: string) => void
}

export const AssemblyWorkbench: React.FC<AssemblyWorkbenchProps> = ({
  project,
  viewport,
  leftRatio,
  onStartResizeSplit,
  onToast,
  onConfirmedNewPage,
  onOpenPage,
}) => {
  const [loading, setLoading] = useState(true)
  const [session, setSession] = useState<AssemblySessionOut | null>(null)
  const [messages, setMessages] = useState<AssemblyMessageOut[]>([])
  const [latestPlan, setLatestPlan] = useState<AssemblyPlanOut | null>(null)
  const [availableSources, setAvailableSources] = useState<ProjectPage[]>([])
  const [focusedInstanceId, setFocusedInstanceId] = useState<string | null>(null)
  const [pickedRefs, setPickedRefs] = useState<AssemblyPickedRef[]>([])
  const [pingSignal, setPingSignal] = useState<{ sourceInstanceId: string; pfId: string; seq: number } | null>(null)
  const [updatingSources, setUpdatingSources] = useState(false)
  const [confirmingPlan, setConfirmingPlan] = useState(false)
  const [sseState, setSseState] = useState<'idle' | 'connected' | 'reconnecting'>('idle')

  const confirmKeyRef = useRef<{ planId: string; key: string } | null>(null)

  const applyWorkbenchData = useCallback((data: {
    session: AssemblySessionOut
    messages: AssemblyMessageOut[]
    latest_plan: AssemblyPlanOut | null
    available_sources: ProjectPage[]
  }) => {
    setSession(data.session)
    setMessages(data.messages)
    setLatestPlan(data.latest_plan)
    setAvailableSources(data.available_sources)
    setFocusedInstanceId((prev) => {
      if (prev && data.session.source_snapshots.some((s) => s.source_instance_id === prev)) {
        return prev
      }
      return data.session.source_snapshots[0]?.source_instance_id ?? null
    })
  }, [])

  // Load active assembly session when project changes
  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setPickedRefs([])
    api
      .getActiveAssemblySession(project.id)
      .then((data) => {
        if (!cancelled) applyWorkbenchData(data)
      })
      .catch((err) => {
        if (!cancelled) {
          onToast(err instanceof ApiError ? err.message : '加载装配工作台失败', 'error')
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [project.id, applyWorkbenchData, onToast])

  // Subscribe to session SSE stream
  useEffect(() => {
    if (!session?.id) {
      setSseState('idle')
      return
    }
    const handleEvent = (ev: AssemblyStreamEvent) => {
      if (ev.type === 'tool.call' && ev.turn_id) {
        setMessages((prev) =>
          prev.map((m) =>
            m.id === ev.turn_id
              ? {
                  ...m,
                  tool_trace: [
                    ...m.tool_trace,
                    { name: ev.name || 'tool', summary: ev.summary || '', error: Boolean(ev.error) },
                  ],
                }
              : m,
          ),
        )
      } else if (ev.type === 'assistant.delta' && ev.turn_id && ev.delta) {
        setMessages((prev) =>
          prev.map((m) => (m.id === ev.turn_id ? { ...m, content: (m.content || '') + ev.delta } : m)),
        )
      } else if (ev.type === 'plan.proposed' && ev.plan) {
        const proposed = ev.plan
        setLatestPlan(proposed)
        setSession((prev) =>
          prev ? { ...prev, status: 'plan_ready', revision: proposed.revision } : prev,
        )
        if (ev.turn_id) {
          setMessages((prev) =>
            prev.map((m) => (m.id === ev.turn_id ? { ...m, plan_id: proposed.id } : m)),
          )
        }
      } else if (ev.type === 'plan.invalidated') {
        setLatestPlan((prev) => (prev && prev.status === 'ready' ? { ...prev, status: 'superseded' } : prev))
        if (typeof ev.revision === 'number') {
          setSession((prev) => (prev ? { ...prev, revision: ev.revision! } : prev))
        }
      } else if (ev.type === 'assistant.completed' && ev.turn_id) {
        setMessages((prev) =>
          prev.map((m) =>
            m.id === ev.turn_id
              ? {
                  ...m,
                  status: 'completed',
                  content: ev.content ?? m.content,
                  plan_id: ev.plan_id ?? m.plan_id,
                  tool_trace: ev.tool_trace ?? m.tool_trace,
                }
              : m,
          ),
        )
      } else if (ev.type === 'turn.completed') {
        setSession((prev) =>
          prev
            ? {
                ...prev,
                active_turn_id: null,
                revision: typeof ev.revision === 'number' ? ev.revision : prev.revision,
              }
            : prev,
        )
      } else if (ev.type === 'turn.failed' && ev.turn_id) {
        const errText = typeof ev.error === 'string' ? ev.error : '讨论失败，请重试'
        setMessages((prev) =>
          prev.map((m) => (m.id === ev.turn_id ? { ...m, status: 'failed', content: errText } : m)),
        )
        setSession((prev) => (prev ? { ...prev, active_turn_id: null } : prev))
        onToast(errText, 'error')
      }
    }

    const unsub = subscribeAssemblyStream(session.id, 0, {
      onEvent: handleEvent,
      onConnectionChange: (st) => setSseState(st),
    })
    return () => {
      unsub()
      setSseState('idle')
    }
  }, [session?.id, onToast])

  const isDiscussing = Boolean(session?.active_turn_id)

  const handleToggleSourcePage = useCallback(
    async (pageId: string) => {
      if (!session || isDiscussing || updatingSources) return
      const currentIds = session.source_snapshots.map((s) => s.page_id)
      const nextIds = currentIds.includes(pageId)
        ? currentIds.filter((id) => id !== pageId)
        : [...currentIds, pageId]
      setUpdatingSources(true)
      try {
        const res = await api.updateAssemblySources(session.id, nextIds, session.revision)
        setSession(res.session)
        setLatestPlan((prev) => (prev && prev.status === 'ready' ? { ...prev, status: 'superseded' } : prev))
        const validInstanceIds = new Set(res.session.source_snapshots.map((s) => s.source_instance_id))
        setPickedRefs((prev) => prev.filter((r) => validInstanceIds.has(r.source_instance_id)))
        setFocusedInstanceId((prev) => {
          if (prev && validInstanceIds.has(prev)) return prev
          const added = res.session.source_snapshots.find((s) => s.page_id === pageId)
          return added?.source_instance_id ?? res.session.source_snapshots[0]?.source_instance_id ?? null
        })
      } catch (err) {
        onToast(err instanceof ApiError ? err.message : '更新源页快照失败', 'error')
      } finally {
        setUpdatingSources(false)
      }
    },
    [session, isDiscussing, updatingSources, onToast],
  )

  const handleRefreshSnapshots = useCallback(async () => {
    if (!session || isDiscussing || updatingSources) return
    const currentIds = session.source_snapshots.map((s) => s.page_id)
    if (!currentIds.length) return
    setUpdatingSources(true)
    try {
      const res = await api.updateAssemblySources(session.id, currentIds, session.revision)
      setSession(res.session)
      setLatestPlan((prev) => (prev && prev.status === 'ready' ? { ...prev, status: 'superseded' } : prev))
      setPickedRefs([])
      setFocusedInstanceId(res.session.source_snapshots[0]?.source_instance_id ?? null)
      onToast('已刷新到源页最新快照', 'success')
    } catch (err) {
      onToast(err instanceof ApiError ? err.message : '刷新快照失败', 'error')
    } finally {
      setUpdatingSources(false)
    }
  }, [session, isDiscussing, updatingSources, onToast])

  const handleSendMessage = useCallback(
    async (content: string) => {
      if (!session || isDiscussing) return
      const refsToSend = [...pickedRefs]
      setPickedRefs([])
      try {
        const res = await api.sendAssemblyMessage(session.id, content, refsToSend)
        setMessages((prev) => [...prev, res.user_message, res.assistant_message])
        setSession((prev) =>
          prev ? { ...prev, active_turn_id: res.turn_id, revision: res.session_revision } : prev,
        )
      } catch (err) {
        setPickedRefs(refsToSend)
        onToast(err instanceof ApiError ? err.message : '发送讨论消息失败', 'error')
      }
    },
    [session, isDiscussing, pickedRefs, onToast],
  )

  const handleResetSession = useCallback(async () => {
    if (isDiscussing || confirmingPlan) return
    setLoading(true)
    setPickedRefs([])
    try {
      const data = await api.createAssemblySession(project.id)
      applyWorkbenchData(data)
      onToast('已开启新的装配会话', 'info')
    } catch (err) {
      onToast(err instanceof ApiError ? err.message : '新建装配会话失败', 'error')
    } finally {
      setLoading(false)
    }
  }, [project.id, isDiscussing, confirmingPlan, applyWorkbenchData, onToast])

  const handleRenamePlan = useCallback(
    async (planId: string, title: string) => {
      if (!session) return
      try {
        const updated = await api.renameAssemblyPlan(planId, title, session.revision)
        setLatestPlan(updated)
        setSession((prev) => (prev ? { ...prev, revision: updated.revision } : prev))
        onToast('已更新新页面名称', 'success')
      } catch (err) {
        onToast(err instanceof ApiError ? err.message : '修改名称失败', 'error')
        throw err
      }
    },
    [session, onToast],
  )

  const handleConfirmPlan = useCallback(
    async (planId: string, pageName: string) => {
      if (!session || confirmingPlan) return
      if (!confirmKeyRef.current || confirmKeyRef.current.planId !== planId) {
        confirmKeyRef.current = {
          planId,
          key: `asm_${planId}_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`,
        }
      }
      setConfirmingPlan(true)
      try {
        const res = await api.confirmAssemblyPlan(planId, {
          expected_revision: session.revision,
          idempotency_key: confirmKeyRef.current.key,
          page_name: pageName,
        })
        confirmKeyRef.current = null
        setLatestPlan((prev) =>
          prev && prev.id === planId
            ? { ...prev, status: 'confirmed', target_page_id: res.page_id, run_id: res.run_id }
            : prev,
        )
        setSession((prev) => (prev ? { ...prev, status: 'confirmed' } : prev))
        onToast(`已创建跨页页面「${res.page?.name || pageName}」，正在自动切换查看生成进度`, 'success')
        await onConfirmedNewPage(res)
      } catch (err) {
        onToast(err instanceof ApiError ? err.message : '确认生成失败', 'error')
      } finally {
        setConfirmingPlan(false)
      }
    },
    [session, confirmingPlan, onToast, onConfirmedNewPage],
  )

  if (loading && !session) {
    return (
      <div className="flex-1 h-full flex items-center justify-center gap-2 text-xs" style={{ color: 'var(--pf-text-muted)' }}>
        <Loader2 className="w-4 h-4 animate-spin" />
        <span>正在加载装配工作台...</span>
      </div>
    )
  }

  return (
    <div className="flex-1 min-w-0 h-full flex overflow-hidden">
      <div style={{ width: `${leftRatio}%` }} className="h-full min-w-0">
        <AssemblyCanvas
          availableSources={availableSources}
          frozenSnapshots={session?.source_snapshots ?? []}
          focusedInstanceId={focusedInstanceId}
          pickedRefs={pickedRefs}
          pingSignal={pingSignal}
          viewport={viewport}
          busy={updatingSources || isDiscussing || confirmingPlan}
          onSelectFocusedInstance={setFocusedInstanceId}
          onToggleSourcePage={handleToggleSourcePage}
          onRefreshSnapshots={handleRefreshSnapshots}
          onPickElement={(ref) => {
            setPickedRefs((prev) =>
              prev.some((x) => x.source_instance_id === ref.source_instance_id && x.pf_id === ref.pf_id)
                ? prev
                : [...prev, ref],
            )
            onToast(`已引用 @${ref.page_name} · ${ref.component_name}`, 'info')
          }}
        />
      </div>

      {/* Resizable Split Handle */}
      <div
        onMouseDown={onStartResizeSplit}
        title="拖拽调整画布与对话栏比例"
        className="w-1.5 shrink-0 transition-colors cursor-col-resize relative z-10 bg-transparent"
      >
        <div
          className="absolute top-1/2 -translate-y-1/2 left-1/2 -translate-x-1/2 w-0.5 h-10 rounded-full transition"
          style={{ backgroundColor: 'var(--pf-border-strong)' }}
        />
      </div>

      <div style={{ width: `${100 - leftRatio}%` }} className="h-full min-w-0">
        <AssemblyChatPane
          session={session}
          messages={messages}
          latestPlan={latestPlan}
          pickedRefs={pickedRefs}
          isDiscussing={isDiscussing}
          confirmingPlan={confirmingPlan}
          sseState={sseState}
          onSendMessage={handleSendMessage}
          onResetSession={handleResetSession}
          onRemovePickedRef={(sourceInstanceId, pfId) =>
            setPickedRefs((prev) =>
              prev.filter((x) => !(x.source_instance_id === sourceInstanceId && x.pf_id === pfId)),
            )
          }
          onFocusPickedRef={(ref) => {
            setFocusedInstanceId(ref.source_instance_id)
            setPingSignal({ sourceInstanceId: ref.source_instance_id, pfId: ref.pf_id, seq: Date.now() })
          }}
          onRenamePlan={handleRenamePlan}
          onConfirmPlan={handleConfirmPlan}
          onOpenConfirmedPage={onOpenPage}
        />
      </div>
    </div>
  )
}
