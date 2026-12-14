import React, { useEffect, useState } from 'react'
import {
  Check,
  ChevronDown,
  ChevronRight,
  FileCode2,
  FolderPlus,
  Link2,
  Pencil,
  Plus,
  Trash2,
  X,
} from 'lucide-react'
import type { Project, ProjectPage } from '../types'

interface ProjectSidebarProps {
  projects: Project[]
  activeProject: Project | null
  activePage: ProjectPage | null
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

  return (
    <aside
      aria-label="项目与页面导航"
      className="pf-panel w-[248px] shrink-0 h-full border-r flex flex-col min-h-0 select-none z-20"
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
    </aside>
  )
}
