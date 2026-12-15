import React, { useEffect, useRef, useState } from 'react'
import {
  AtSign,
  Check,
  ChevronDown,
  ChevronRight,
  FileCode2,
  FolderPlus,
  Link2,
  MousePointerClick,
  Pencil,
  Plus,
  Trash2,
  Type,
  X,
  Zap,
} from 'lucide-react'
import type { PageControlItem, Project, ProjectPage, VisualRoleTarget, WorkspaceMode } from '../types'

interface LogicRuleItem {
  trigger: string | null
  detail: string
}

function parseControlLogic(raw?: string): LogicRuleItem[] {
  if (!raw || !raw.trim()) return []
  return raw
    .split('|')
    .map((s) => s.trim())
    .filter(Boolean)
    .map((seg) => {
      const m = seg.match(/^([^:：]{1,12})[:：]\s*(.+)$/)
      if (m) {
        return { trigger: m[1].trim(), detail: m[2].trim() }
      }
      return { trigger: null, detail: seg }
    })
}

function getTriggerBadgeStyle(trigger: string): React.CSSProperties {
  if (/^(点击|双击|回车|输入|联动)/.test(trigger)) {
    return {
      backgroundColor: 'var(--pf-mode-define-bg)',
      borderColor: 'var(--pf-mode-define-border)',
      color: 'var(--pf-mode-define-text)',
    }
  }
  if (/^(禁用|校验|条件|限制|必填|警告)/.test(trigger)) {
    return {
      backgroundColor: 'var(--pf-mode-edit-bg)',
      borderColor: 'var(--pf-mode-edit-border)',
      color: 'var(--pf-mode-edit-text)',
    }
  }
  return {
    backgroundColor: 'var(--pf-bg-subtle)',
    borderColor: 'var(--pf-border-strong)',
    color: 'var(--pf-text-secondary)',
  }
}

interface ProjectSidebarProps {
  projects: Project[]
  activeProject: Project | null
  activePage: ProjectPage | null
  workspaceMode: WorkspaceMode
  pageControls: PageControlItem[]
  selectedControlId: string | null
  referencedControlIds: string[]
  onFocusControl: (pfId: string) => void
  onPingControl: (pfId: string) => void
  onToggleReferenceControl: (ctrl: PageControlItem) => void
  onConvertControlRole: (pfId: string, targetRole: VisualRoleTarget) => void
  createFormOpen: boolean
  onSetCreateFormOpen: (open: boolean) => void
  onSelectProject: (id: string) => void
  onSelectPage: (projectId: string, pageId: string) => void
  onCreateProject: (name: string) => Promise<void>
  onRenameProject: (id: string, name: string) => Promise<void>
  onDeleteProject: (id: string) => Promise<void>
  onCreatePage: (projectId: string, name: string) => Promise<void>
  onRenamePage: (pageId: string, name: string) => Promise<void>
  onDeletePage: (pageId: string) => Promise<void>
}

export const StudioRailAndNav: React.FC<ProjectSidebarProps> = ({
  projects,
  activeProject,
  activePage,
  workspaceMode,
  pageControls,
  selectedControlId,
  referencedControlIds,
  onFocusControl,
  onPingControl,
  onToggleReferenceControl,
  onConvertControlRole,
  createFormOpen,
  onSetCreateFormOpen,
  onSelectProject,
  onSelectPage,
  onCreateProject,
  onRenameProject,
  onDeleteProject,
  onCreatePage,
  onRenamePage,
  onDeletePage,
}) => {
  const [newName, setNewName] = useState('')
  const [renamingId, setRenamingId] = useState<string | null>(null)
  const [renameText, setRenameText] = useState('')
  const [expandedProjects, setExpandedProjects] = useState<Record<string, boolean>>({})
  const [addingPageProjectId, setAddingPageProjectId] = useState<string | null>(null)
  const [newPageName, setNewPageName] = useState('')
  const [renamingPageId, setRenamingPageId] = useState<string | null>(null)
  const [renamePageText, setRenamePageText] = useState('')
  const [editPagesExpanded, setEditPagesExpanded] = useState(false)
  const [expandedLogicIds, setExpandedLogicIds] = useState<Record<string, boolean>>({})
  const controlRowRefs = useRef<Record<string, HTMLDivElement | null>>({})

  useEffect(() => {
    setExpandedLogicIds({})
  }, [activePage?.id])

  const toggleLogicExpand = (pfId: string) => {
    setExpandedLogicIds((prev) => ({ ...prev, [pfId]: !prev[pfId] }))
  }

  const renderLogicPanel = (rules: LogicRuleItem[]) => (
    <div
      onClick={(e) => e.stopPropagation()}
      className="mt-1.5 rounded-md px-2 py-1.5 border border-l-2 space-y-1.5 select-text cursor-default"
      style={{
        backgroundColor: 'var(--pf-bg-subtle)',
        borderColor: 'var(--pf-divider)',
        borderLeftColor: 'var(--pf-accent-border)',
      }}
    >
      <div
        className="flex items-center justify-between gap-1.5 text-[10px] font-semibold"
        style={{ color: 'var(--pf-text-muted)' }}
      >
        <span className="inline-flex items-center gap-1">
          <Zap className="w-3 h-3 shrink-0" style={{ color: 'var(--pf-accent)' }} />
          <span>交互逻辑：</span>
        </span>
        {rules.length > 1 && <span className="font-mono font-normal">{rules.length} 条</span>}
      </div>

      <div className="space-y-1.5">
        {rules.map((item, idx) => (
          <div
            key={idx}
            className={`flex items-start gap-1.5 text-[11px] leading-relaxed ${idx > 0 ? 'pt-1 border-t' : ''}`}
            style={idx > 0 ? { borderColor: 'var(--pf-divider)' } : undefined}
          >
            {item.trigger ? (
              <>
                <span
                  className="px-1.5 py-0.2 rounded border text-[9px] font-medium shrink-0 mt-0.5"
                  style={getTriggerBadgeStyle(item.trigger)}
                >
                  {item.trigger}
                </span>
                <span className="text-[10px] opacity-55 shrink-0 mt-0.5 select-none" aria-hidden="true">
                  →
                </span>
              </>
            ) : (
              <span className="text-[11px] opacity-55 shrink-0 select-none" aria-hidden="true">
                •
              </span>
            )}
            <span className="min-w-0 break-words" style={{ color: 'var(--pf-text)' }}>
              {item.detail}
            </span>
          </div>
        ))}
      </div>
    </div>
  )

  useEffect(() => {
    if (workspaceMode === 'edit' && selectedControlId) {
      const el = controlRowRefs.current[selectedControlId]
      if (el) {
        el.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
      }
    }
  }, [workspaceMode, selectedControlId])

  useEffect(() => {
    if (activeProject?.id) {
      setExpandedProjects((prev) =>
        prev[activeProject.id] === undefined ? { ...prev, [activeProject.id]: true } : prev,
      )
    }
  }, [activeProject?.id])

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!newName.trim()) return
    await onCreateProject(newName.trim())
    setNewName('')
    onSetCreateFormOpen(false)
  }

  const handleRenameSubmit = async (id: string) => {
    if (!renameText.trim()) {
      setRenamingId(null)
      return
    }
    await onRenameProject(id, renameText.trim())
    setRenamingId(null)
  }

  const handleCreatePageSubmit = async (e: React.FormEvent, projectId: string) => {
    e.preventDefault()
    if (!newPageName.trim()) return
    await onCreatePage(projectId, newPageName.trim())
    setNewPageName('')
    setAddingPageProjectId(null)
  }

  const handleRenamePageSubmit = async (pageId: string) => {
    if (!renamePageText.trim()) {
      setRenamingPageId(null)
      return
    }
    await onRenamePage(pageId, renamePageText.trim())
    setRenamingPageId(null)
  }

  if (workspaceMode === 'edit') {
    const activePages = activeProject?.pages || []
    const buttonCount = pageControls.filter((c) => c.role === 'button').length
    const textboxCount = pageControls.filter((c) => c.role === 'textbox').length

    return (
      <aside
        aria-label="编辑模式页面与控件列表"
        className="pf-panel w-[248px] shrink-0 h-full border-r flex flex-col min-h-0 select-none z-20"
        style={{ borderColor: 'var(--pf-border)' }}
      >
        {/* Top Section: Collapsible Compact Page Switcher (collapsed by default) */}
        <div className="border-b shrink-0" style={{ borderColor: 'var(--pf-border)' }}>
          <button
            type="button"
            onClick={() => setEditPagesExpanded((v) => !v)}
            className="w-full h-10 px-3 flex items-center justify-between gap-2 hover:bg-[var(--pf-bg-card-hover)] transition cursor-pointer"
            title={editPagesExpanded ? '收起页面切换' : '展开切换同项目页面'}
          >
            <div className="flex items-center gap-1.5 min-w-0 flex-1">
              {editPagesExpanded ? (
                <ChevronDown className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--pf-text-muted)' }} />
              ) : (
                <ChevronRight className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--pf-text-muted)' }} />
              )}
              <FileCode2 className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--pf-accent)' }} />
              <div className="min-w-0 text-left">
                <div className="text-[11px] font-medium truncate" style={{ color: 'var(--pf-text)' }}>
                  {activePage?.name || activeProject?.name || '未选择页面'}
                </div>
              </div>
            </div>
            {activePage && activePage.current_version > 0 && (
              <span
                className="text-[10px] font-mono px-1.5 py-0.5 rounded shrink-0"
                style={{ backgroundColor: 'var(--pf-bg-subtle)', color: 'var(--pf-text-muted)' }}
              >
                V{activePage.current_version}
              </span>
            )}
          </button>

          {editPagesExpanded && activeProject && (
            <div
              className="max-h-40 overflow-y-auto px-2 pb-2 pt-1 space-y-0.5 border-t"
              style={{ borderColor: 'var(--pf-divider)', backgroundColor: 'var(--pf-bg-subtle)' }}
            >
              {activePages.map((pg) => {
                const isCur = activePage?.id === pg.id
                return (
                  <button
                    key={pg.id}
                    type="button"
                    onClick={() => {
                      onSelectPage(activeProject.id, pg.id)
                      setEditPagesExpanded(false)
                    }}
                    className={`w-full px-2 py-1.5 rounded-md text-left flex items-center justify-between gap-1.5 text-[11px] cursor-pointer transition ${
                      isCur ? 'pf-btn-accent-soft font-medium' : 'pf-btn-ghost'
                    }`}
                  >
                    <span className="truncate flex items-center gap-1.5">
                      {pg.page_type === 'flow' ? (
                        <Link2 className="w-3 h-3 shrink-0" style={{ color: 'var(--pf-accent)' }} />
                      ) : (
                        <FileCode2 className="w-3 h-3 shrink-0" style={{ color: isCur ? 'var(--pf-accent)' : 'var(--pf-text-muted)' }} />
                      )}
                      <span className="truncate">{pg.name}</span>
                    </span>
                    <span className="text-[10px] font-mono shrink-0" style={{ color: 'var(--pf-text-muted)' }}>
                      {pg.current_version > 0 ? `V${pg.current_version}` : '草稿'}
                    </span>
                  </button>
                )
              })}
            </div>
          )}
        </div>

        {/* Bottom Section (>= 70% height): Flat Control List (Buttons & Textboxes ONLY) */}
        <div className="flex-1 min-h-0 flex flex-col">
          <div
            className="h-9 px-3 border-b flex items-center justify-between gap-2 shrink-0"
            style={{ borderColor: 'var(--pf-divider)' }}
          >
            <span className="text-[11px] font-semibold uppercase tracking-wider" style={{ color: 'var(--pf-text-muted)' }}>
              页面控件 ({pageControls.length})
            </span>
            <span className="text-[10px] font-mono" style={{ color: 'var(--pf-text-muted)' }}>
              按钮 {buttonCount} · 文本 {textboxCount}
            </span>
          </div>

          <div className="flex-1 overflow-y-auto p-2 space-y-1.5">
            {pageControls.length === 0 ? (
              <div className="px-3 py-8 text-center space-y-1.5">
                <p className="text-xs font-medium" style={{ color: 'var(--pf-text-secondary)' }}>
                  当前页未扫描到按钮或文本框
                </p>
                <p className="text-[11px] leading-relaxed" style={{ color: 'var(--pf-text-muted)' }}>
                  可在画布中点选任意贴图，使用工具条将其转为「按钮」或「文本框」。
                </p>
              </div>
            ) : (
              pageControls.map((ctrl) => {
                const isSel = selectedControlId === ctrl.pf_id
                const isBtn = ctrl.role === 'button'
                const logicRules = parseControlLogic(ctrl.logic)
                const hasLogic = logicRules.length > 0
                const isLogicOpen = Boolean(expandedLogicIds[ctrl.pf_id])
                return (
                  <div
                    key={ctrl.pf_id}
                    ref={(el) => {
                      controlRowRefs.current[ctrl.pf_id] = el
                    }}
                    onClick={() => onFocusControl(ctrl.pf_id)}
                    className={`group rounded-lg border px-2.5 py-2 cursor-pointer transition space-y-1.5 ${
                      isSel ? 'ring-1 ring-blue-500/40 shadow-sm' : 'hover:bg-[var(--pf-bg-card-hover)]'
                    }`}
                    style={{
                      borderColor: isSel ? '#3b82f6' : 'var(--pf-border)',
                      borderLeftWidth: isSel ? '3px' : '1px',
                      borderLeftColor: isSel ? '#3b82f6' : 'var(--pf-border)',
                      backgroundColor: isSel ? 'rgba(59,130,246,0.14)' : 'var(--pf-bg-panel)',
                    }}
                  >
                    <div className="flex items-center justify-between gap-1.5 min-w-0">
                      <div className="flex items-center gap-1 min-w-0 flex-1">
                        {hasLogic && (
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation()
                              toggleLogicExpand(ctrl.pf_id)
                            }}
                            title={isLogicOpen ? '收起交互逻辑' : '查看交互逻辑'}
                            aria-label={isLogicOpen ? '收起交互逻辑' : '查看交互逻辑'}
                            className="inline-flex items-center gap-0.5 px-1 py-0.5 rounded hover:bg-[var(--pf-bg-subtle)] shrink-0 cursor-pointer"
                            style={{ color: 'var(--pf-text-muted)' }}
                          >
                            {isLogicOpen ? (
                              <ChevronDown className="w-3 h-3" />
                            ) : (
                              <ChevronRight className="w-3 h-3" />
                            )}
                            <Zap className="w-2.5 h-2.5" style={{ color: 'var(--pf-accent)' }} />
                          </button>
                        )}
                        {isBtn ? (
                          <MousePointerClick className="w-3.5 h-3.5 shrink-0" style={{ color: isSel ? '#3b82f6' : 'var(--pf-accent)' }} />
                        ) : (
                          <Type className="w-3.5 h-3.5 shrink-0" style={{ color: isSel ? '#3b82f6' : '#10b981' }} />
                        )}
                        <span
                          className={`text-xs truncate ${isSel ? 'font-semibold' : 'font-medium'}`}
                          style={{ color: 'var(--pf-text)' }}
                          title={ctrl.label}
                        >
                          {ctrl.label}
                        </span>
                      </div>
                      <span
                        className="text-[10px] px-1.5 py-0.5 rounded shrink-0 font-medium"
                        style={{
                          backgroundColor: isBtn ? 'rgba(59,130,246,0.15)' : 'rgba(16,185,129,0.15)',
                          color: isBtn ? '#3b82f6' : '#10b981',
                        }}
                      >
                        {isBtn ? '按钮' : '文本框'}
                      </span>
                    </div>

                    {hasLogic && isLogicOpen && renderLogicPanel(logicRules)}

                    {/* Hover / Selected Quick 3-State Switcher */}
                    <div
                      className={`items-center gap-1 pt-0.5 ${isSel ? 'flex' : 'hidden group-hover:flex'}`}
                      onClick={(e) => e.stopPropagation()}
                    >
                      {([
                        { id: 'texture', label: '转贴图' },
                        { id: 'button', label: '按钮' },
                        { id: 'textbox', label: '文本框' },
                      ] as const).map((opt) => {
                        const isCurRole = ctrl.role === opt.id
                        return (
                          <button
                            key={opt.id}
                            type="button"
                            disabled={isCurRole}
                            onClick={() => onConvertControlRole(ctrl.pf_id, opt.id)}
                            className={`flex-1 py-0.5 rounded text-[10px] border transition cursor-pointer disabled:cursor-default ${
                              isCurRole ? 'font-semibold opacity-95' : 'hover:opacity-90 opacity-75'
                            }`}
                            style={{
                              borderColor: isCurRole ? '#3b82f6' : 'var(--pf-border)',
                              backgroundColor: isCurRole ? 'rgba(59,130,246,0.18)' : 'var(--pf-bg-subtle)',
                              color: isCurRole ? '#3b82f6' : 'var(--pf-text-secondary)',
                            }}
                          >
                            {opt.label}
                          </button>
                        )
                      })}
                    </div>
                  </div>
                )
              })
            )}
          </div>
        </div>
      </aside>
    )
  }

  const defineButtonCount = pageControls.filter((c) => c.role === 'button').length
  const defineTextboxCount = pageControls.filter((c) => c.role === 'textbox').length

  return (
    <aside
      aria-label="项目与页面导航"
      className="pf-panel w-[248px] shrink-0 h-full border-r flex flex-col min-h-0 select-none z-20"
      style={{ borderColor: 'var(--pf-border)' }}
    >
      {/* Top Section (~42% height): Expandable Project -> Page Tree */}
      <div
        className="h-[42%] min-h-[160px] flex flex-col min-h-0 border-b shrink-0"
        style={{ borderColor: 'var(--pf-border)' }}
      >
      {/* Sidebar Header */}
      <div
        className="h-10 px-3 border-b flex items-center justify-between gap-2 shrink-0"
        style={{ borderColor: 'var(--pf-divider)' }}
      >
        <span className="text-[11px] font-semibold uppercase tracking-wider" style={{ color: 'var(--pf-text-muted)' }}>
          项目与页面
        </span>
        <button
          type="button"
          onClick={() => onSetCreateFormOpen(!createFormOpen)}
          title="新建原型项目"
          className="pf-btn-ghost h-6 px-1.5 text-[11px] flex items-center gap-1 cursor-pointer"
        >
          <FolderPlus className="w-3.5 h-3.5" style={{ color: 'var(--pf-accent)' }} />
          <span>新建</span>
        </button>
      </div>

      {/* Inline Create Project Form */}
      {createFormOpen && (
        <div className="p-2.5 border-b shrink-0" style={{ borderColor: 'var(--pf-divider)' }}>
          <form onSubmit={handleCreate} className="space-y-2">
            <input
              autoFocus
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Escape') {
                  onSetCreateFormOpen(false)
                  setNewName('')
                }
              }}
              placeholder="输入项目名称..."
              maxLength={60}
              className="pf-input w-full px-2.5 py-1.5 text-xs"
            />
            <div className="flex items-center justify-end gap-1.5">
              <button
                type="button"
                onClick={() => {
                  onSetCreateFormOpen(false)
                  setNewName('')
                }}
                className="pf-btn-ghost px-2 py-1 text-[11px] cursor-pointer"
              >
                取消
              </button>
              <button
                type="submit"
                className="pf-btn-primary px-2.5 py-1 text-[11px] font-medium cursor-pointer"
              >
                创建
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Expandable Project -> Page Tree */}
      <div className="flex-1 overflow-y-auto p-2 space-y-1">
        {projects.length === 0 ? (
          <div className="px-3 py-10 text-center space-y-2.5">
            <p className="text-xs leading-relaxed" style={{ color: 'var(--pf-text-muted)' }}>
              暂无项目，创建一个项目开始原型设计
            </p>
            <button
              type="button"
              onClick={() => onSetCreateFormOpen(true)}
              className="pf-btn-primary px-3 py-1.5 text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer"
            >
              <Plus className="w-3.5 h-3.5" />
              新建项目
            </button>
          </div>
        ) : (
          projects.map((p) => {
            const active = p.id === activeProject?.id
            const isRenaming = renamingId === p.id
            const isExpanded = expandedProjects[p.id] ?? active
            const screenPages = (p.pages || []).filter((pg) => pg.page_type === 'screen')
            const flowPage = (p.pages || []).find((pg) => pg.page_type === 'flow') || null
            const anyRunning = p.is_running || (p.pages || []).some((pg) => pg.is_running)

            return (
              <div key={p.id} className="space-y-0.5">
                {/* Project Row */}
                <div
                  onClick={() => {
                    if (isRenaming) return
                    onSelectProject(p.id)
                    setExpandedProjects((prev) => ({ ...prev, [p.id]: true }))
                  }}
                  className={`group px-1.5 py-1.5 rounded-md transition cursor-pointer flex items-center justify-between gap-1 ${
                    active ? 'bg-[var(--pf-bg-subtle)] font-medium' : 'hover:bg-[var(--pf-bg-card-hover)]'
                  }`}
                >
                  {isRenaming ? (
                    <div className="flex items-center gap-1 flex-1 min-w-0" onClick={(e) => e.stopPropagation()}>
                      <input
                        autoFocus
                        value={renameText}
                        onChange={(e) => setRenameText(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter') handleRenameSubmit(p.id)
                          if (e.key === 'Escape') setRenamingId(null)
                        }}
                        className="pf-input flex-1 min-w-0 px-2 py-0.5 text-xs"
                      />
                      <button
                        type="button"
                        onClick={() => handleRenameSubmit(p.id)}
                        className="pf-btn-ghost p-0.5 cursor-pointer"
                        style={{ color: 'var(--pf-success-text)' }}
                      >
                        <Check className="w-3.5 h-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => setRenamingId(null)}
                        className="pf-btn-ghost p-0.5 cursor-pointer"
                      >
                        <X className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  ) : (
                    <>
                      <div className="flex items-center gap-1 min-w-0 flex-1">
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation()
                            setExpandedProjects((prev) => ({ ...prev, [p.id]: !isExpanded }))
                          }}
                          className="pf-btn-ghost p-0.5 shrink-0 cursor-pointer"
                          title={isExpanded ? '折叠页面列表' : '展开页面列表'}
                        >
                          {isExpanded ? (
                            <ChevronDown className="w-3.5 h-3.5" />
                          ) : (
                            <ChevronRight className="w-3.5 h-3.5" />
                          )}
                        </button>
                        <span
                          className={`w-1.5 h-1.5 rounded-full shrink-0 ${anyRunning ? 'animate-ping' : ''}`}
                          style={{
                            backgroundColor:
                              anyRunning || active ? 'var(--pf-accent)' : 'var(--pf-text-muted)',
                          }}
                        />
                        <span
                          className="text-xs truncate ml-0.5"
                          style={{ color: active ? 'var(--pf-text)' : 'var(--pf-text-secondary)' }}
                        >
                          {p.name}
                        </span>
                      </div>

                      <div className="flex items-center gap-0.5 shrink-0" onClick={(e) => e.stopPropagation()}>
                        <div className="hidden group-hover:flex items-center gap-0.5">
                          <button
                            type="button"
                            title="重命名项目"
                            onClick={() => {
                              setRenamingId(p.id)
                              setRenameText(p.name)
                            }}
                            className="pf-btn-ghost p-1 cursor-pointer"
                          >
                            <Pencil className="w-3 h-3" />
                          </button>
                          <button
                            type="button"
                            disabled={anyRunning}
                            title={anyRunning ? 'AI 运行中禁止删除' : '删除项目'}
                            onClick={() => {
                              if (
                                !anyRunning &&
                                window.confirm(`确定删除项目「${p.name}」及其所有页面和历史版本？`)
                              ) {
                                onDeleteProject(p.id)
                              }
                            }}
                            className="pf-btn-ghost p-1 disabled:opacity-35 cursor-pointer"
                            style={{ color: anyRunning ? undefined : 'var(--pf-danger-text)' }}
                          >
                            <Trash2 className="w-3 h-3" />
                          </button>
                        </div>
                        <span
                          className="text-[10px] font-mono tabular-nums px-1 group-hover:hidden"
                          style={{ color: 'var(--pf-text-muted)' }}
                        >
                          {screenPages.length}
                        </span>
                      </div>
                    </>
                  )}
                </div>

                {/* Expanded Page Tree */}
                {isExpanded && (
                  <div
                    className="ml-3 pl-2 border-l space-y-0.5 py-0.5"
                    style={{ borderColor: 'var(--pf-divider)' }}
                  >
                    {screenPages.map((pg) => {
                      const isCurrentPage = active && activePage?.id === pg.id
                      const isRenamingPg = renamingPageId === pg.id
                      const canDeletePg = screenPages.length > 1 && !pg.is_running
                      return (
                        <div
                          key={pg.id}
                          onClick={() => !isRenamingPg && onSelectPage(p.id, pg.id)}
                          className={`group/pg px-2 py-1.5 rounded-md transition cursor-pointer flex items-center justify-between gap-1.5 ${
                            isCurrentPage ? 'pf-btn-accent-soft font-medium' : 'pf-btn-ghost'
                          }`}
                        >
                          {isRenamingPg ? (
                            <div
                              className="flex items-center gap-1 flex-1 min-w-0"
                              onClick={(e) => e.stopPropagation()}
                            >
                              <input
                                autoFocus
                                value={renamePageText}
                                onChange={(e) => setRenamePageText(e.target.value)}
                                onKeyDown={(e) => {
                                  if (e.key === 'Enter') handleRenamePageSubmit(pg.id)
                                  if (e.key === 'Escape') setRenamingPageId(null)
                                }}
                                className="pf-input flex-1 min-w-0 px-1.5 py-0.5 text-[11px]"
                              />
                              <button
                                type="button"
                                onClick={() => handleRenamePageSubmit(pg.id)}
                                className="pf-btn-ghost p-0.5 cursor-pointer"
                                style={{ color: 'var(--pf-success-text)' }}
                              >
                                <Check className="w-3 h-3" />
                              </button>
                              <button
                                type="button"
                                onClick={() => setRenamingPageId(null)}
                                className="pf-btn-ghost p-0.5 cursor-pointer"
                              >
                                <X className="w-3 h-3" />
                              </button>
                            </div>
                          ) : (
                            <>
                              <div className="flex items-center gap-1.5 min-w-0 flex-1">
                                <FileCode2
                                  className="w-3.5 h-3.5 shrink-0"
                                  style={{
                                    color: isCurrentPage ? 'var(--pf-accent)' : 'var(--pf-text-muted)',
                                  }}
                                />
                                <span
                                  className="text-[11px] truncate"
                                  style={{
                                    color: isCurrentPage ? 'var(--pf-text)' : 'var(--pf-text-secondary)',
                                  }}
                                >
                                  {pg.name}
                                </span>
                              </div>

                              <div
                                className="flex items-center gap-0.5 shrink-0"
                                onClick={(e) => e.stopPropagation()}
                              >
                                <div className="hidden group-hover/pg:flex items-center gap-0.5">
                                  <button
                                    type="button"
                                    title="重命名页面"
                                    onClick={() => {
                                      setRenamingPageId(pg.id)
                                      setRenamePageText(pg.name)
                                    }}
                                    className="pf-btn-ghost p-0.5 cursor-pointer"
                                  >
                                    <Pencil className="w-2.5 h-2.5" />
                                  </button>
                                  <button
                                    type="button"
                                    disabled={!canDeletePg}
                                    title={
                                      pg.is_running
                                        ? 'AI 运行中禁止删除'
                                        : screenPages.length <= 1
                                          ? '项目至少需保留 1 个单页'
                                          : '删除页面（不影响已生成的联调版本）'
                                    }
                                    onClick={() => {
                                      if (
                                        canDeletePg &&
                                        window.confirm(
                                          `确定删除页面「${pg.name}」？已生成的联调原型版本不受影响。`,
                                        )
                                      ) {
                                        onDeletePage(pg.id)
                                      }
                                    }}
                                    className="pf-btn-ghost p-0.5 disabled:opacity-30 cursor-pointer"
                                    style={{ color: canDeletePg ? 'var(--pf-danger-text)' : undefined }}
                                  >
                                    <Trash2 className="w-2.5 h-2.5" />
                                  </button>
                                </div>
                                <span
                                  className="text-[10px] font-mono tabular-nums"
                                  style={{
                                    color: pg.is_running
                                      ? 'var(--pf-accent)'
                                      : pg.current_version > 0
                                        ? 'var(--pf-accent-text)'
                                        : 'var(--pf-text-muted)',
                                  }}
                                >
                                  {pg.is_running ? '运行中' : pg.current_version > 0 ? `V${pg.current_version}` : '草稿'}
                                </span>
                              </div>
                            </>
                          )}
                        </div>
                      )
                    })}

                    {/* Inline + 新建页面 */}
                    {addingPageProjectId === p.id ? (
                      <form
                        onSubmit={(e) => handleCreatePageSubmit(e, p.id)}
                        className="pt-0.5 flex items-center gap-1"
                      >
                        <input
                          autoFocus
                          value={newPageName}
                          onChange={(e) => setNewPageName(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === 'Escape') {
                              setAddingPageProjectId(null)
                              setNewPageName('')
                            }
                          }}
                          placeholder="新页面名称..."
                          maxLength={40}
                          className="pf-input flex-1 min-w-0 px-2 py-1 text-[11px]"
                        />
                        <button
                          type="submit"
                          className="pf-btn-primary px-2 py-1 text-[10px] cursor-pointer shrink-0"
                        >
                          添加
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            setAddingPageProjectId(null)
                            setNewPageName('')
                          }}
                          className="pf-btn-ghost p-1 cursor-pointer shrink-0"
                        >
                          <X className="w-3 h-3" />
                        </button>
                      </form>
                    ) : (
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation()
                          setAddingPageProjectId(p.id)
                          setNewPageName('')
                        }}
                        className="pf-btn-ghost w-full px-2 py-1 rounded-md text-[11px] flex items-center gap-1.5 cursor-pointer"
                        style={{ color: 'var(--pf-text-muted)' }}
                      >
                        <Plus className="w-3 h-3" />
                        <span>新建页面</span>
                      </button>
                    )}

                    {/* Pinned Unique Flow Prototype Node */}
                    {flowPage && (
                      <div className="pt-1 mt-1 border-t" style={{ borderColor: 'var(--pf-divider)' }}>
                        <div
                          onClick={() => onSelectPage(p.id, flowPage.id)}
                          className={`px-2 py-1.5 rounded-md transition cursor-pointer flex items-center justify-between gap-1.5 ${
                            active && activePage?.id === flowPage.id
                              ? 'pf-btn-accent-soft font-medium'
                              : 'pf-btn-ghost'
                          }`}
                        >
                          <div className="flex items-center gap-1.5 min-w-0 flex-1">
                            <Link2 className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--pf-accent)' }} />
                            <span
                              className="text-[11px] truncate font-medium"
                              style={{
                                color:
                                  active && activePage?.id === flowPage.id
                                    ? 'var(--pf-accent-text)'
                                    : 'var(--pf-text)',
                              }}
                            >
                              {flowPage.name}
                            </span>
                          </div>
                          <span
                            className="text-[10px] font-mono tabular-nums shrink-0"
                            style={{
                              color: flowPage.is_running
                                ? 'var(--pf-accent)'
                                : flowPage.current_version > 0
                                  ? 'var(--pf-accent-text)'
                                  : 'var(--pf-text-muted)',
                            }}
                          >
                            {flowPage.is_running
                              ? '联调中'
                              : flowPage.current_version > 0
                                ? `V${flowPage.current_version}`
                                : '未装配'}
                          </span>
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </div>
            )
          })
        )}
      </div>
      </div>

      {/* Bottom Section (Define Mode): Flat Current-Page Controls with Ping + Reference to Chat */}
      <div className="flex-1 min-h-0 flex flex-col">
        <div
          className="h-9 px-3 border-b flex items-center justify-between gap-2 shrink-0"
          style={{ borderColor: 'var(--pf-divider)' }}
        >
          <span className="text-[11px] font-semibold uppercase tracking-wider" style={{ color: 'var(--pf-text-muted)' }}>
            本页控件 ({pageControls.length})
          </span>
          <span className="text-[10px] font-mono" style={{ color: 'var(--pf-text-muted)' }}>
            按钮 {defineButtonCount} · 文本 {defineTextboxCount}
          </span>
        </div>

        <div className="flex-1 overflow-y-auto p-2 space-y-1">
          {pageControls.length === 0 ? (
            <div className="px-3 py-6 text-center space-y-1">
              <p className="text-[11px] font-medium" style={{ color: 'var(--pf-text-secondary)' }}>
                当前页暂无按钮或文本框
              </p>
              <p className="text-[10px] leading-relaxed" style={{ color: 'var(--pf-text-muted)' }}>
                生成原型后将自动列出交互控件，可点击定位或加入对话引用。
              </p>
            </div>
          ) : (
            pageControls.map((ctrl) => {
              const isBtn = ctrl.role === 'button'
              const isReferenced = referencedControlIds.includes(ctrl.pf_id)
              const logicRules = parseControlLogic(ctrl.logic)
              const hasLogic = logicRules.length > 0
              const isLogicOpen = Boolean(expandedLogicIds[ctrl.pf_id])
              return (
                <div
                  key={ctrl.pf_id}
                  onClick={() => onPingControl(ctrl.pf_id)}
                  title="点击在画布中闪亮定位（不影响原型点击交互）"
                  className={`group rounded-lg border px-2 py-1.5 cursor-pointer transition ${
                    isReferenced ? 'ring-1 ring-blue-500/35' : 'hover:bg-[var(--pf-bg-card-hover)]'
                  }`}
                  style={{
                    borderColor: isReferenced ? 'var(--pf-mode-define-border)' : 'var(--pf-border)',
                    backgroundColor: isReferenced ? 'var(--pf-mode-define-bg)' : 'var(--pf-bg-panel)',
                  }}
                >
                  <div className="flex items-center justify-between gap-1.5">
                    <div className="flex items-center gap-1 min-w-0 flex-1">
                      {hasLogic && (
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation()
                            toggleLogicExpand(ctrl.pf_id)
                          }}
                          title={isLogicOpen ? '收起交互逻辑' : '查看交互逻辑'}
                          aria-label={isLogicOpen ? '收起交互逻辑' : '查看交互逻辑'}
                          className="inline-flex items-center gap-0.5 px-1 py-0.5 rounded hover:bg-[var(--pf-bg-subtle)] shrink-0 cursor-pointer"
                          style={{ color: 'var(--pf-text-muted)' }}
                        >
                          {isLogicOpen ? (
                            <ChevronDown className="w-3 h-3" />
                          ) : (
                            <ChevronRight className="w-3 h-3" />
                          )}
                          <Zap className="w-2.5 h-2.5" style={{ color: 'var(--pf-accent)' }} />
                        </button>
                      )}
                      {isBtn ? (
                        <MousePointerClick
                          className="w-3.5 h-3.5 shrink-0"
                          style={{ color: isReferenced ? 'var(--pf-mode-define-text)' : 'var(--pf-accent)' }}
                        />
                      ) : (
                        <Type
                          className="w-3.5 h-3.5 shrink-0"
                          style={{ color: isReferenced ? 'var(--pf-mode-define-text)' : '#10b981' }}
                        />
                      )}
                      <span
                        className="text-xs truncate"
                        style={{ color: 'var(--pf-text)' }}
                        title={ctrl.label}
                      >
                        {ctrl.label}
                      </span>
                    </div>

                    <div className="flex items-center gap-1 shrink-0">
                      <span
                        className="text-[9px] px-1.5 py-0.5 rounded font-medium"
                        style={{
                          backgroundColor: isBtn ? 'rgba(59,130,246,0.12)' : 'rgba(16,185,129,0.12)',
                          color: isBtn ? '#3b82f6' : '#10b981',
                        }}
                      >
                        {isBtn ? '按钮' : '文本'}
                      </span>
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation()
                          onToggleReferenceControl(ctrl)
                        }}
                        title={isReferenced ? '已引用，点击取消' : '引用到 AI 对话'}
                        aria-label={isReferenced ? '已引用，点击取消' : '引用到 AI 对话'}
                        className={`w-5 h-5 rounded-full flex items-center justify-center border transition cursor-pointer ${
                          isReferenced
                            ? 'opacity-100'
                            : 'opacity-0 group-hover:opacity-100 hover:scale-105'
                        }`}
                        style={
                          isReferenced
                            ? {
                                backgroundColor: 'var(--pf-mode-define-text)',
                                borderColor: 'var(--pf-mode-define-text)',
                                color: '#ffffff',
                              }
                            : {
                                backgroundColor: 'var(--pf-bg-subtle)',
                                borderColor: 'var(--pf-border-strong)',
                                color: 'var(--pf-mode-define-text)',
                              }
                        }
                      >
                        <AtSign className="w-3 h-3 shrink-0" />
                      </button>
                    </div>
                  </div>

                  {hasLogic && isLogicOpen && renderLogicPanel(logicRules)}
                </div>
              )
            })
          )}
        </div>
      </div>
    </aside>
  )
}
