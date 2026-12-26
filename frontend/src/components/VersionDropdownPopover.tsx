import React, { useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Check, ChevronDown, History, Loader2, MessageSquarePlus, Pencil, Trash2, X } from 'lucide-react'
import type { ProjectVersion, ShellLayout } from '../types'

interface VersionDropdownPopoverProps {
  versions: ProjectVersion[]
  selectedVersion: number | null
  latestVersion: number
  shellLayout: ShellLayout
  closeSignal: number
  disabledDelete?: boolean
  onSelectVersion: (versionNum: number) => void
  onUpdateCommitMessage?: (versionNum: number, commitMessage: string) => Promise<void>
  onDeleteVersion?: (versionNum: number) => Promise<void>
}

function formatLocalTime(iso: string): string {
  if (!iso) return ''
  const hasTz = /[zZ]|[+-]\d{2}:?\d{2}$/.test(iso)
  const d = new Date(hasTz ? iso : `${iso}Z`)
  if (Number.isNaN(d.getTime())) return ''
  return d.toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  })
}

export const VersionDropdownPopover: React.FC<VersionDropdownPopoverProps> = ({
  versions,
  selectedVersion,
  latestVersion,
  shellLayout,
  closeSignal,
  disabledDelete = false,
  onSelectVersion,
  onUpdateCommitMessage,
  onDeleteVersion,
}) => {
  const [open, setOpen] = useState(false)
  const [editingVersionNum, setEditingVersionNum] = useState<number | null>(null)
  const [deletingVersionNum, setDeletingVersionNum] = useState<number | null>(null)
  const [draft, setDraft] = useState('')
  const [isComposing, setIsComposing] = useState(false)
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState('')
  const [pos, setPos] = useState<{ top: number; left: number; openUp: boolean }>({
    top: 0,
    left: 0,
    openUp: false,
  })

  const triggerRef = useRef<HTMLButtonElement | null>(null)
  const popoverRef = useRef<HTMLDivElement | null>(null)
  const inputRef = useRef<HTMLInputElement | null>(null)

  const sortedDesc = useMemo(
    () => [...versions].sort((a, b) => b.version_num - a.version_num),
    [versions],
  )

  const currentVer = useMemo(
    () => sortedDesc.find((v) => v.version_num === selectedVersion) ?? sortedDesc[0] ?? null,
    [sortedDesc, selectedVersion],
  )

  const updatePosition = () => {
    const el = triggerRef.current
    if (!el) return
    const rect = el.getBoundingClientRect()
    const popWidth = Math.min(360, window.innerWidth - 24)
    const spaceBelow = window.innerHeight - rect.bottom
    const openUp = spaceBelow < 280 && rect.top > spaceBelow
    const left = Math.max(12, Math.min(rect.left, window.innerWidth - popWidth - 12))
    const top = openUp ? Math.max(12, rect.top - 6) : rect.bottom + 6
    setPos({ top, left, openUp })
  }

  const closeAll = () => {
    setOpen(false)
    setEditingVersionNum(null)
    setDraft('')
    setSaveError('')
  }

  // External close signal (iframe pointerdown or entering present mode)
  useEffect(() => {
    if (closeSignal > 0) {
      closeAll()
    }
  }, [closeSignal])

  // Position & global close listeners (mousedown, blur, Escape, resize/scroll)
  useEffect(() => {
    if (!open) return
    updatePosition()

    const onMouseDown = (e: MouseEvent) => {
      const target = e.target as Node | null
      if (
        target &&
        (triggerRef.current?.contains(target) || popoverRef.current?.contains(target))
      ) {
        return
      }
      closeAll()
    }
    const onBlur = () => closeAll()
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        if (editingVersionNum !== null) return
        e.preventDefault()
        e.stopPropagation()
        closeAll()
      }
    }
    const onViewportChange = () => updatePosition()

    window.addEventListener('mousedown', onMouseDown, true)
    window.addEventListener('blur', onBlur)
    window.addEventListener('keydown', onKeyDown, true)
    window.addEventListener('resize', onViewportChange)
    window.addEventListener('scroll', onViewportChange, true)
    return () => {
      window.removeEventListener('mousedown', onMouseDown, true)
      window.removeEventListener('blur', onBlur)
      window.removeEventListener('keydown', onKeyDown, true)
      window.removeEventListener('resize', onViewportChange)
      window.removeEventListener('scroll', onViewportChange, true)
    }
  }, [open, editingVersionNum])

  useEffect(() => {
    if (editingVersionNum !== null) {
      window.setTimeout(() => inputRef.current?.focus(), 0)
    }
  }, [editingVersionNum])

  const startEdit = (e: React.MouseEvent, v: ProjectVersion) => {
    e.stopPropagation()
    setEditingVersionNum(v.version_num)
    setDraft(v.commit_message || '')
    setSaveError('')
    setIsComposing(false)
  }

  const cancelEdit = (e?: React.SyntheticEvent) => {
    e?.stopPropagation()
    setEditingVersionNum(null)
    setDraft('')
    setSaveError('')
  }

  const handleSave = async (versionNum: number) => {
    if (!onUpdateCommitMessage || saving) return
    setSaving(true)
    setSaveError('')
    try {
      await onUpdateCommitMessage(versionNum, draft)
      setEditingVersionNum(null)
      setDraft('')
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : '保存失败，请重试')
    } finally {
      setSaving(false)
    }
  }

  const handleDelete = async (e: React.MouseEvent, versionNum: number) => {
    e.stopPropagation()
    if (!onDeleteVersion || disabledDelete || deletingVersionNum !== null) return
    if (!window.confirm(`删除 V${versionNum}？其他版本编号保持不变。`)) return
    setDeletingVersionNum(versionNum)
    try {
      await onDeleteVersion(versionNum)
      if (editingVersionNum === versionNum) {
        setEditingVersionNum(null)
        setDraft('')
      }
    } finally {
      setDeletingVersionNum(null)
    }
  }

  const triggerLabel = currentVer
    ? `V${currentVer.version_num}${currentVer.parent_version > 0 ? ` (基于 V${currentVer.parent_version})` : ' (首版)'}${
        currentVer.version_num === latestVersion ? ' · 最新' : ''
      }`
    : '无版本'

  const triggerSummary =
    currentVer?.commit_message?.trim() ||
    currentVer?.suggested_commit_message?.trim() ||
    currentVer?.prompt_summary?.trim() ||
    ''

  const borderRadius =
    shellLayout === 'floating-figma'
      ? '9999px'
      : shellLayout === 'clinical-console'
        ? '2px'
        : 'var(--pf-radius-sm)'

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-label="切换版本或编辑版本摘要"
        aria-expanded={open}
        title={triggerSummary ? `${triggerLabel} — ${triggerSummary}` : triggerLabel}
        className="pf-btn flex items-center gap-1.5 px-2.5 py-1 max-w-[260px] shrink-0 cursor-pointer"
        style={{ borderRadius, color: 'var(--pf-text)' }}
      >
        <History className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--pf-accent)' }} />
        <span className="text-xs font-mono truncate">{triggerLabel}</span>
        {currentVer?.commit_message?.trim() && (
          <span
            className="text-[11px] truncate max-w-[96px] hidden sm:inline"
            style={{ color: 'var(--pf-text-muted)' }}
          >
            · {currentVer.commit_message.trim()}
          </span>
        )}
        <ChevronDown
          className={`w-3 h-3 shrink-0 transition-transform ${open ? 'rotate-180' : ''}`}
          style={{ color: 'var(--pf-text-muted)' }}
        />
      </button>

      {open &&
        createPortal(
          <div
            ref={popoverRef}
            className="fixed z-50 w-[min(360px,calc(100vw-24px))] max-h-[min(420px,60vh)] overflow-y-auto rounded-xl border shadow-2xl p-1.5 space-y-1"
            style={{
              top: pos.top,
              left: pos.left,
              transform: pos.openUp ? 'translateY(-100%)' : undefined,
              backgroundColor: 'var(--pf-bg-elevated)',
              borderColor: 'var(--pf-border-strong)',
              color: 'var(--pf-text)',
            }}
          >
            <div
              className="px-2 py-1 text-[10px] font-medium flex items-center justify-between border-b"
              style={{ color: 'var(--pf-text-muted)', borderColor: 'var(--pf-divider)' }}
            >
              <span>历史版本 ({sortedDesc.length})</span>
              <span>点左侧图标写摘要</span>
            </div>

            {sortedDesc.map((v) => {
              const isSelected = v.version_num === selectedVersion
              const isLatest = v.version_num === latestVersion
              const isEditing = editingVersionNum === v.version_num
              const formalMsg = (v.commit_message || '').trim()
              const suggestedMsg = (v.suggested_commit_message || '').trim()
              const fallbackPrompt = (v.prompt_summary || '').trim()
              const showGhost = isEditing && draft === '' && !isComposing && Boolean(suggestedMsg)

              return (
                <div
                  key={v.id}
                  onClick={() => {
                    if (isEditing) return
                    onSelectVersion(v.version_num)
                    closeAll()
                  }}
                  className={`group rounded-lg px-2 py-1.5 transition border ${
                    isEditing ? 'cursor-default' : 'cursor-pointer'
                  }`}
                  style={{
                    backgroundColor: isSelected ? 'var(--pf-accent-soft)' : 'transparent',
                    borderColor: isSelected ? 'var(--pf-accent)' : 'transparent',
                  }}
                >
                  <div className="flex items-start gap-2">
                    {onUpdateCommitMessage && (
                      <button
                        type="button"
                        onClick={(e) => startEdit(e, v)}
                        title={formalMsg ? '编辑变更摘要' : '添加变更摘要'}
                        className="mt-0.5 p-1 rounded hover:opacity-80 cursor-pointer shrink-0"
                        style={{
                          color: formalMsg ? 'var(--pf-accent)' : 'var(--pf-text-muted)',
                          backgroundColor: 'var(--pf-bg-subtle)',
                        }}
                      >
                        {formalMsg ? (
                          <Pencil className="w-3 h-3" />
                        ) : (
                          <MessageSquarePlus className="w-3 h-3" />
                        )}
                      </button>
                    )}

                    <div className="min-w-0 flex-1 space-y-0.5">
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5 min-w-0">
                          <span className="text-xs font-mono font-semibold">V{v.version_num}</span>
                          <span className="text-[10px] font-mono opacity-65">
                            {v.parent_version > 0 ? `←V${v.parent_version}` : '首版'}
                          </span>
                          {isLatest && (
                            <span
                              className="text-[9px] px-1.5 py-0.2 rounded-full font-medium"
                              style={{
                                backgroundColor: 'var(--pf-accent-soft)',
                                color: 'var(--pf-accent)',
                              }}
                            >
                              最新
                            </span>
                          )}
                        </div>
                        <div className="flex items-center gap-1.5 shrink-0">
                          <span className="text-[10px] font-mono" style={{ color: 'var(--pf-text-muted)' }}>
                            {formatLocalTime(v.created_at)}
                          </span>
                          {onDeleteVersion && !isEditing && (
                            <button
                              type="button"
                              disabled={disabledDelete || deletingVersionNum !== null}
                              onClick={(e) => void handleDelete(e, v.version_num)}
                              title={disabledDelete ? '任务运行中，暂不可删除版本' : `删除 V${v.version_num}`}
                              className="p-0.5 rounded opacity-0 group-hover:opacity-100 focus:opacity-100 hover:bg-red-500/15 text-red-400 cursor-pointer disabled:opacity-30 disabled:cursor-not-allowed transition"
                            >
                              {deletingVersionNum === v.version_num ? (
                                <Loader2 className="w-3 h-3 animate-spin" />
                              ) : (
                                <Trash2 className="w-3 h-3" />
                              )}
                            </button>
                          )}
                        </div>
                      </div>

                      {!isEditing ? (
                        <div className="text-[11px] leading-snug break-words">
                          {formalMsg ? (
                            <span style={{ color: 'var(--pf-text)' }}>{formalMsg}</span>
                          ) : suggestedMsg ? (
                            <span className="italic" style={{ color: 'var(--pf-text-muted)' }}>
                              建议：{suggestedMsg}
                            </span>
                          ) : (
                            <span style={{ color: 'var(--pf-text-muted)', opacity: 0.75 }}>
                              {fallbackPrompt || '未填写版本说明'}
                            </span>
                          )}
                        </div>
                      ) : (
                        <div
                          className="pt-1 space-y-1.5"
                          onClick={(e) => e.stopPropagation()}
                        >
                          <div className="relative">
                            {showGhost && (
                              <div
                                aria-hidden="true"
                                className="pointer-events-none absolute inset-0 flex items-center justify-between px-2.5 pr-16 text-xs overflow-hidden"
                              >
                                <span
                                  className="truncate italic"
                                  style={{ color: 'var(--pf-text-muted)', opacity: 0.65 }}
                                >
                                  {suggestedMsg}
                                </span>
                              </div>
                            )}
                            <input
                              ref={inputRef}
                              type="text"
                              value={draft}
                              maxLength={200}
                              disabled={saving}
                              placeholder={suggestedMsg ? '' : '输入本版变更摘要（回车保存，留空清空）'}
                              onCompositionStart={() => setIsComposing(true)}
                              onCompositionEnd={() => setIsComposing(false)}
                              onChange={(e) => setDraft(e.target.value)}
                              onKeyDown={(e) => {
                                if (e.nativeEvent.isComposing || e.keyCode === 229) return
                                if ((e.key === 'Tab' || e.key === 'ArrowRight') && draft === '' && suggestedMsg) {
                                  e.preventDefault()
                                  e.stopPropagation()
                                  setDraft(suggestedMsg)
                                  return
                                }
                                if (e.key === 'Enter') {
                                  e.preventDefault()
                                  e.stopPropagation()
                                  void handleSave(v.version_num)
                                  return
                                }
                                if (e.key === 'Escape') {
                                  e.preventDefault()
                                  e.stopPropagation()
                                  cancelEdit()
                                }
                              }}
                              className="pf-input w-full px-2.5 py-1.5 text-xs bg-transparent"
                              style={{ paddingRight: showGhost ? '4.5rem' : undefined }}
                            />
                            {showGhost && (
                              <button
                                type="button"
                                onMouseDown={(e) => e.preventDefault()}
                                onClick={() => setDraft(suggestedMsg)}
                                className="absolute right-1.5 top-1/2 -translate-y-1/2 px-1.5 py-0.5 rounded text-[10px] font-medium cursor-pointer"
                                style={{
                                  backgroundColor: 'var(--pf-bg-subtle)',
                                  color: 'var(--pf-accent)',
                                  border: '1px solid var(--pf-border)',
                                }}
                              >
                                Tab 采纳
                              </button>
                            )}
                          </div>

                          {saveError && (
                            <div className="text-[10px]" style={{ color: 'var(--pf-danger-text)' }}>
                              {saveError}
                            </div>
                          )}

                          <div className="flex items-center justify-between gap-2">
                            <span className="text-[10px] font-mono" style={{ color: 'var(--pf-text-muted)' }}>
                              {draft.length}/200
                            </span>
                            <div className="flex items-center gap-1.5">
                              <button
                                type="button"
                                disabled={saving}
                                onMouseDown={(e) => e.preventDefault()}
                                onClick={cancelEdit}
                                className="pf-btn px-2 py-0.5 text-[10px] flex items-center gap-1 cursor-pointer disabled:opacity-45"
                              >
                                <X className="w-3 h-3" />
                                取消
                              </button>
                              <button
                                type="button"
                                disabled={saving}
                                onMouseDown={(e) => e.preventDefault()}
                                onClick={() => void handleSave(v.version_num)}
                                className="pf-btn-primary px-2 py-0.5 text-[10px] flex items-center gap-1 cursor-pointer disabled:opacity-45"
                              >
                                {saving ? (
                                  <Loader2 className="w-3 h-3 animate-spin" />
                                ) : (
                                  <Check className="w-3 h-3" />
                                )}
                                保存
                              </button>
                            </div>
                          </div>
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              )
            })}
          </div>,
          document.body,
        )}
    </>
  )
}
