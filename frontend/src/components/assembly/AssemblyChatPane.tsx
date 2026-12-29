import React, { useEffect, useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import rehypeSanitize from 'rehype-sanitize'
import remarkGfm from 'remark-gfm'
import {
  ChevronDown,
  ChevronRight,
  Crosshair,
  Eye,
  Loader2,
  RotateCcw,
  Send,
  ShieldCheck,
  Wrench,
  X,
} from 'lucide-react'
import type {
  AssemblyMessageOut,
  AssemblyPickedRef,
  AssemblyPlanOut,
  AssemblySessionOut,
} from '../../types'
import { AssemblyPlanCard } from './AssemblyPlanCard'

interface AssemblyChatPaneProps {
  session: AssemblySessionOut | null
  messages: AssemblyMessageOut[]
  latestPlan: AssemblyPlanOut | null
  pickedRefs: AssemblyPickedRef[]
  isDiscussing: boolean
  confirmingPlan: boolean
  sseState: 'idle' | 'connected' | 'reconnecting'
  onSendMessage: (content: string) => Promise<void>
  onResetSession: () => Promise<void>
  onRemovePickedRef: (sourceInstanceId: string, pfId: string) => void
  onFocusPickedRef: (ref: AssemblyPickedRef) => void
  onRenamePlan: (planId: string, title: string) => Promise<void>
  onConfirmPlan: (planId: string, pageName: string) => Promise<void>
  onOpenConfirmedPage: (pageId: string) => void
}

const TOOL_LABELS: Record<string, string> = {
  list_source_files: '列出冻结源页文件',
  read_source_file: '只读查阅源码',
  grep_source_files: '检索控件与状态',
  view_source_image: '查看页面素材',
  propose_assembly_plan: '提交装配确认卡片',
}

export const AssemblyChatPane: React.FC<AssemblyChatPaneProps> = ({
  session,
  messages,
  latestPlan,
  pickedRefs,
  isDiscussing,
  confirmingPlan,
  sseState,
  onSendMessage,
  onResetSession,
  onRemovePickedRef,
  onFocusPickedRef,
  onRenamePlan,
  onConfirmPlan,
  onOpenConfirmedPage,
}) => {
  const [draft, setDraft] = useState('')
  const [expandedTraces, setExpandedTraces] = useState<Record<string, boolean>>({})
  const bottomRef = useRef<HTMLDivElement | null>(null)
  const inputRef = useRef<HTMLTextAreaElement | null>(null)

  const lastMessageContent = messages[messages.length - 1]?.content
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages.length, lastMessageContent, latestPlan?.id])

  const hasSources = (session?.source_snapshots.length || 0) > 0
  const canSend = Boolean(draft.trim() && hasSources && !isDiscussing && !confirmingPlan)

  const handleSubmit = async () => {
    if (!canSend) return
    const text = draft.trim()
    setDraft('')
    await onSendMessage(text)
  }

  return (
    <div
      className="h-full flex flex-col border-l min-w-0"
      style={{ borderColor: 'var(--pf-divider)', backgroundColor: 'var(--pf-bg-panel)' }}
    >
      {/* Header */}
      <div
        className="px-3.5 py-2.5 border-b flex items-center justify-between gap-2 shrink-0"
        style={{ borderColor: 'var(--pf-divider)' }}
      >
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <span className="text-xs font-semibold" style={{ color: 'var(--pf-text)' }}>
              装配对话
            </span>
            <span
              className="px-2 py-0.5 rounded-full text-[10px] font-medium inline-flex items-center gap-1"
              style={{
                backgroundColor: 'color-mix(in srgb, #10b981 12%, transparent)',
                color: 'var(--pf-success-text, #059669)',
              }}
            >
              <ShieldCheck className="w-3 h-3" />
              <span>只读讨论 · 可查源码/看图</span>
            </span>
          </div>
          <div className="text-[10px] mt-0.5" style={{ color: 'var(--pf-text-muted)' }}>
            多轮对齐跨页跳转与状态，确认卡片后按无损宿主壳新建页面 V1
          </div>
        </div>

        <div className="flex items-center gap-1.5 shrink-0">
          {sseState === 'reconnecting' && (
            <span className="text-[10px]" style={{ color: 'var(--pf-warn-text, #d97706)' }}>
              重连中...
            </span>
          )}
          <button
            type="button"
            disabled={isDiscussing || confirmingPlan}
            onClick={() => void onResetSession()}
            title="开启新一轮装配会话"
            className="pf-btn-ghost px-2 py-1 rounded-md text-[11px] inline-flex items-center gap-1 cursor-pointer disabled:opacity-40"
          >
            <RotateCcw className="w-3 h-3" />
            <span>新会话</span>
          </button>
        </div>
      </div>

      {/* Messages Feed */}
      <div className="flex-1 min-h-0 overflow-y-auto px-3.5 py-3 space-y-3">
        {messages.length === 0 ? (
          <div
            className="rounded-xl border p-4 space-y-2 text-xs"
            style={{ borderColor: 'var(--pf-border)', backgroundColor: 'var(--pf-bg-subtle)' }}
          >
            <div className="font-semibold" style={{ color: 'var(--pf-text)' }}>
              如何使用装配工作台
            </div>
            <ol className="list-decimal pl-4 space-y-1 text-[11px] leading-relaxed" style={{ color: 'var(--pf-text-secondary)' }}>
              <li>在左侧顶部勾选要组合的源页面（最多 8 页，支持再次勾选已有跨页页面）。</li>
              <li>在左侧画布聚焦页面并点选具体控件，自动带入 <code className="font-mono">@页面·控件</code> 引用。</li>
              <li>描述跨页跳转与共享状态，AI 会只读查阅源码与素材并反问澄清。</li>
              <li>确认卡片后，AI 仅生成声明式编排配置，后端确定性拼装无损宿主壳并自动切到新页面。</li>
            </ol>
          </div>
        ) : (
          messages.map((msg) => {
            const isUser = msg.role === 'user'
            const traceOpen = Boolean(expandedTraces[msg.id])
            const attachedPlan =
              !isUser && latestPlan && msg.plan_id === latestPlan.id ? latestPlan : null

            return (
              <div key={msg.id} className={`flex flex-col gap-1.5 ${isUser ? 'items-end' : 'items-start'}`}>
                {isUser ? (
                  <div
                    className="max-w-[90%] rounded-xl px-3 py-2 text-xs space-y-1.5"
                    style={{
                      backgroundColor: 'var(--pf-accent)',
                      color: '#fff',
                    }}
                  >
                    {msg.references.length > 0 && (
                      <div className="flex flex-wrap gap-1">
                        {msg.references.map((ref, idx) => (
                          <button
                            key={`${ref.source_instance_id}-${ref.pf_id}-${idx}`}
                            type="button"
                            onClick={() => onFocusPickedRef(ref)}
                            className="px-1.5 py-0.5 rounded bg-white/20 hover:bg-white/30 text-[10px] font-medium inline-flex items-center gap-1 cursor-pointer"
                          >
                            <Crosshair className="w-2.5 h-2.5" />
                            <span>@{ref.page_name} · {ref.component_name}</span>
                          </button>
                        ))}
                      </div>
                    )}
                    <div className="whitespace-pre-wrap leading-relaxed">{msg.content}</div>
                  </div>
                ) : (
                  <div className="w-full space-y-2">
                    {/* Collapsible Read-Only Tool Trace */}
                    {msg.tool_trace.length > 0 && (
                      <div
                        className="rounded-lg border px-2.5 py-1.5 text-[11px]"
                        style={{ borderColor: 'var(--pf-divider)', backgroundColor: 'var(--pf-bg-subtle)' }}
                      >
                        <button
                          type="button"
                          onClick={() =>
                            setExpandedTraces((prev) => ({ ...prev, [msg.id]: !prev[msg.id] }))
                          }
                          className="w-full flex items-center justify-between gap-2 cursor-pointer"
                          style={{ color: 'var(--pf-text-secondary)' }}
                        >
                          <span className="inline-flex items-center gap-1.5 font-medium">
                            {msg.status === 'running' ? (
                              <Loader2 className="w-3 h-3 animate-spin" style={{ color: 'var(--pf-accent)' }} />
                            ) : (
                              <Wrench className="w-3 h-3" style={{ color: 'var(--pf-text-muted)' }} />
                            )}
                            <span>只读查阅记录 ({msg.tool_trace.length})</span>
                          </span>
                          {traceOpen ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
                        </button>
                        {traceOpen && (
                          <div className="mt-1.5 pt-1.5 border-t space-y-1" style={{ borderColor: 'var(--pf-divider)' }}>
                            {msg.tool_trace.map((toolName, idx) => (
                              <div
                                key={idx}
                                className="flex items-center gap-1.5 text-[10px] font-mono"
                                style={{ color: 'var(--pf-text-muted)' }}
                              >
                                <Eye className="w-2.5 h-2.5 shrink-0" />
                                <span>{toolName}</span>
                                <span className="opacity-75 truncate">· {TOOL_LABELS[toolName] || '只读查询'}</span>
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    )}

                    {/* Assistant Text (Markdown rendered) */}
                    <div
                      className="rounded-xl border px-3.5 py-2.5 text-xs leading-relaxed"
                      style={{
                        borderColor: msg.status === 'failed' ? 'var(--pf-danger-text)' : 'var(--pf-border)',
                        backgroundColor: 'var(--pf-bg-elevated)',
                        color: msg.status === 'failed' ? 'var(--pf-danger-text)' : 'var(--pf-text)',
                      }}
                    >
                      {msg.content ? (
                        <div className="space-y-2 break-words [&_h1]:text-sm [&_h1]:font-semibold [&_h2]:text-[13px] [&_h2]:font-semibold [&_h3]:text-xs [&_h3]:font-semibold [&_h3]:mt-2 [&_p]:leading-relaxed [&_ul]:list-disc [&_ul]:pl-4 [&_ul]:space-y-1 [&_ol]:list-decimal [&_ol]:pl-4 [&_ol]:space-y-1 [&_strong]:font-semibold [&_code]:font-mono [&_code]:text-[11px] [&_code]:px-1 [&_code]:py-0.5 [&_code]:rounded [&_code]:bg-black/5 dark:[&_code]:bg-white/10 [&_pre]:rounded-lg [&_pre]:p-2.5 [&_pre]:overflow-x-auto [&_pre]:text-[11px] [&_pre]:leading-relaxed [&_pre]:bg-black/5 dark:[&_pre]:bg-white/10 [&_pre_code]:bg-transparent [&_pre_code]:p-0 [&_blockquote]:border-l-2 [&_blockquote]:pl-2.5 [&_blockquote]:opacity-85 [&_table]:w-full [&_table]:border-collapse [&_th]:border [&_th]:px-2 [&_th]:py-1 [&_th]:text-left [&_td]:border [&_td]:px-2 [&_td]:py-1">
                          <ReactMarkdown
                            remarkPlugins={[remarkGfm]}
                            rehypePlugins={[rehypeSanitize]}
                          >
                            {msg.content}
                          </ReactMarkdown>
                        </div>
                      ) : (
                        <span className="inline-flex items-center gap-1.5" style={{ color: 'var(--pf-text-muted)' }}>
                          <Loader2 className="w-3.5 h-3.5 animate-spin" />
                          <span>正在只读分析源页源码与交互结构...</span>
                        </span>
                      )}
                    </div>

                    {/* Inline Structured Confirmation Card */}
                    {attachedPlan && session && (
                      <AssemblyPlanCard
                        plan={attachedPlan}
                        sources={session.source_snapshots}
                        confirming={confirmingPlan}
                        onRenameTitle={onRenamePlan}
                        onConfirm={onConfirmPlan}
                        onContinueDiscuss={() => inputRef.current?.focus()}
                        onOpenConfirmedPage={onOpenConfirmedPage}
                      />
                    )}
                  </div>
                )}
              </div>
            )
          })
        )}

        {/* Fallback: if latestPlan exists but wasn't linked to any message row */}
        {latestPlan && session && !messages.some((m) => m.plan_id === latestPlan.id) && (
          <AssemblyPlanCard
            plan={latestPlan}
            sources={session.source_snapshots}
            confirming={confirmingPlan}
            onRenameTitle={onRenamePlan}
            onConfirm={onConfirmPlan}
            onContinueDiscuss={() => inputRef.current?.focus()}
            onOpenConfirmedPage={onOpenConfirmedPage}
          />
        )}

        <div ref={bottomRef} />
      </div>

      {/* Composer */}
      <div
        className="p-3 border-t space-y-2 shrink-0"
        style={{ borderColor: 'var(--pf-divider)', backgroundColor: 'var(--pf-bg-panel)' }}
      >
        {pickedRefs.length > 0 && (
          <div className="flex flex-wrap gap-1.5">
            {pickedRefs.map((ref) => (
              <span
                key={`${ref.source_instance_id}:${ref.pf_id}`}
                className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full border text-[10px] font-medium"
                style={{
                  borderColor: 'var(--pf-accent)',
                  backgroundColor: 'color-mix(in srgb, var(--pf-accent) 10%, transparent)',
                  color: 'var(--pf-accent-text)',
                }}
              >
                <button
                  type="button"
                  onClick={() => onFocusPickedRef(ref)}
                  className="inline-flex items-center gap-1 cursor-pointer"
                  title="点击定位到对应源页控件"
                >
                  <Crosshair className="w-2.5 h-2.5" />
                  <span>@{ref.page_name} · {ref.component_name}</span>
                </button>
                <button
                  type="button"
                  onClick={() => onRemovePickedRef(ref.source_instance_id, ref.pf_id)}
                  className="hover:opacity-75 cursor-pointer"
                  aria-label="移除引用"
                >
                  <X className="w-2.5 h-2.5" />
                </button>
              </span>
            ))}
          </div>
        )}

        <div className="flex items-end gap-2">
          <textarea
            ref={inputRef}
            rows={3}
            value={draft}
            disabled={!hasSources || isDiscussing || confirmingPlan}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault()
                void handleSubmit()
              }
            }}
            placeholder={
              !hasSources
                ? '请先在左侧顶部勾选至少 1 个已孵化源页面...'
                : isDiscussing
                  ? 'AI 正在只读分析与回复中...'
                  : '描述页面间的跳转、共享状态或提问（Enter 发送，Shift+Enter 换行）'
            }
            className="pf-input flex-1 min-w-0 px-3 py-2 text-xs resize-none leading-relaxed"
          />
          <button
            type="button"
            disabled={!canSend}
            onClick={() => void handleSubmit()}
            className="pf-btn-primary h-9 px-3.5 rounded-lg text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-40 shrink-0"
          >
            {isDiscussing ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Send className="w-3.5 h-3.5" />}
            <span>发送</span>
          </button>
        </div>
      </div>
    </div>
  )
}
