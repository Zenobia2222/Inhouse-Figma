import React, { useEffect, useState } from 'react'
import {
  Blocks,
  Check,
  ChevronDown,
  ChevronRight,
  FileCode2,
  FileText,
  FileUp,
  FolderKanban,
  History,
  KeyRound,
  Layers,
  Link2,
  Pencil,
  Plus,
  Trash2,
  Undo2,
  X,
} from 'lucide-react'
import type { Project, ProjectPage, ProjectVersion, SharedElement } from '../types'

export type NavTab = 'projects' | 'versions' | 'elements' | null

interface StudioRailAndNavProps {
  activeNav: NavTab
  projects: Project[]
  activeProject: Project | null
  activePage: ProjectPage | null
  versions: ProjectVersion[]
  selectedVersion: number | null
  sharedElements: SharedElement[]
  attachedElementIds: string[]
  createFormOpen: boolean
  onSetCreateFormOpen: (open: boolean) => void
  onToggleNav: (tab: Exclude<NavTab, null>) => void
  onSelectProject: (id: string) => void
  onSelectPage: (projectId: string, pageId: string) => void
  onCreateProject: (name: string) => Promise<void>
  onRenameProject: (id: string, name: string) => Promise<void>
  onDeleteProject: (id: string) => Promise<void>
  onCreatePage: (projectId: string, name: string) => Promise<void>
  onRenamePage: (pageId: string, name: string) => Promise<void>
  onDeletePage: (pageId: string) => Promise<void>
  onSelectVersion: (v: number) => void
  onSetBaseline: (v: number) => Promise<void>
  onToggleQuickElement: (el: SharedElement) => void
  onOpenFullElements: () => void
  onOpenImportHtml: () => void
  onOpenSfsGenerator: () => void
  onOpenByokModal: () => void
}

export const StudioRailAndNav: React.FC<StudioRailAndNavProps> = ({
  activeNav,
  projects,
  activeProject,
  activePage,
  versions,
  selectedVersion,
  sharedElements,
  attachedElementIds,
  createFormOpen,
  onSetCreateFormOpen,
  onToggleNav,
  onSelectProject,
  onSelectPage,
  onCreateProject,
  onRenameProject,
  onDeleteProject,
  onCreatePage,
  onRenamePage,
  onDeletePage,
  onSelectVersion,
  onSetBaseline,
  onToggleQuickElement,
  onOpenFullElements,
  onOpenImportHtml,
  onOpenSfsGenerator,
  onOpenByokModal,
}) => {
  const [newName, setNewName] = useState('')
  const [renamingId, setRenamingId] = useState<string | null>(null)
  const [renameText, setRenameText] = useState('')
  const [expandedProjects, setExpandedProjects] = useState<Record<string, boolean>>({})
  const [addingPageProjectId, setAddingPageProjectId] = useState<string | null>(null)
  const [newPageName, setNewPageName] = useState('')
  const [renamingPageId, setRenamingPageId] = useState<string | null>(null)
  const [renamePageText, setRenamePageText] = useState('')
  const visionEnabled = true

  useEffect(() => {
    if (activeProject?.id) {
      setExpandedProjects((prev) => (prev[activeProject.id] === undefined ? { ...prev, [activeProject.id]: true } : prev))
    }
  }, [activeProject?.id])

  const isActiveBusy = Boolean(activePage?.is_running ?? activeProject?.is_running)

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
    <div className="flex shrink-0 h-full select-none z-20">
      {/* 52px Slim Studio Icon Rail */}
      <nav
        aria-label="工作台左侧功能轨"
        className="pf-panel w-[52px] border-r flex flex-col items-center py-2.5 justify-between"
        style={{ borderColor: 'var(--pf-border)' }}
      >
        <div className="flex flex-col items-center gap-1.5">
          {(
            [
              { id: 'projects', icon: FolderKanban, label: '项目' },
              { id: 'versions', icon: History, label: '版本' },
              { id: 'elements', icon: Blocks, label: '图元' },
            ] as const
          ).map((item) => {
            const Icon = item.icon
            const active = activeNav === item.id
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => onToggleNav(item.id)}
                title={`${item.label}面板`}
                className={`w-10 h-11 flex flex-col items-center justify-center gap-1 text-[10px] transition cursor-pointer ${
                  active ? 'pf-btn-accent-soft font-medium' : 'pf-btn-ghost'
                }`}
              >
                <Icon className="w-4 h-4" />
                <span>{item.label}</span>
              </button>
            )
          })}
        </div>

        <div className="flex flex-col items-center gap-1.5">
          <div className="w-6 h-px my-1" style={{ backgroundColor: 'var(--pf-border)' }} />
          <button
            type="button"
            disabled={!activeProject || isActiveBusy}
            onClick={onOpenImportHtml}
            title="导入已有 HTML 到当前页面"
            className="pf-btn-ghost w-10 h-10 flex flex-col items-center justify-center gap-0.5 text-[10px] disabled:opacity-35 cursor-pointer"
          >
            <FileUp className="w-4 h-4" />
            <span>导入</span>
          </button>
          <button
            type="button"
            disabled={!activeProject || isActiveBusy}
            onClick={onOpenSfsGenerator}
            title="基于当前页面生成 SFS 文档"
            className="pf-btn-ghost w-10 h-10 flex flex-col items-center justify-center gap-0.5 text-[10px] disabled:opacity-35 cursor-pointer"
          >
            <FileText className="w-4 h-4" />
            <span>SFS</span>
          </button>
          <button
            type="button"
            title="个人 API 密钥（BYOK）"
            onClick={onOpenByokModal}
            className="pf-btn-ghost relative w-10 h-10 flex flex-col items-center justify-center gap-0.5 text-[10px] cursor-pointer"
          >
            <KeyRound className="w-4 h-4" />
            <span>密钥</span>
          </button>
        </div>
      </nav>

      {/* Collapsible 260px Contextual Navigator Drawer */}
      {activeNav && (
        <aside
          className="pf-panel w-[268px] border-r flex flex-col min-h-0"
          style={{ borderColor: 'var(--pf-border)' }}
        >
          {/* Drawer Header */}
          <div
            className="h-11 px-3.5 border-b flex items-center justify-between shrink-0"
            style={{ borderColor: 'var(--pf-border)' }}
          >
            <span className="text-xs font-semibold flex items-center gap-1.5 truncate" style={{ color: 'var(--pf-text)' }}>
              {activeNav === 'projects' && '个人项目空间'}
              {activeNav === 'versions' && (activePage ? `版本快照 · ${activePage.name}` : '线性版本快照')}
              {activeNav === 'elements' && '快捷图元库'}
            </span>
            <button
              type="button"
              onClick={() => onToggleNav(activeNav)}
              title="收起面板"
              className="pf-btn-ghost p-1 cursor-pointer shrink-0"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>

          {/* Drawer Content: PROJECTS -> EXPANDABLE PAGE TREE */}
          {activeNav === 'projects' && (
            <div className="flex-1 flex flex-col min-h-0">
              <div className="p-3 shrink-0">
                {!createFormOpen ? (
                  <button
                    type="button"
                    onClick={() => onSetCreateFormOpen(true)}
                    className="pf-btn-primary w-full py-2 px-3 text-xs font-medium flex items-center justify-center gap-1.5 cursor-pointer"
                  >
                    <Plus className="w-3.5 h-3.5" />
                    新建原型项目
                  </button>
                ) : (
                  <form onSubmit={handleCreate} className="pf-card space-y-2 p-2.5">
                    <input
                      autoFocus
                      value={newName}
                      onChange={(e) => setNewName(e.target.value)}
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
                )}
              </div>

              <div className="flex-1 overflow-y-auto px-2.5 pb-3 space-y-1.5">
                {projects.length === 0 ? (
                  <div className="px-3 py-10 text-center text-xs leading-relaxed" style={{ color: 'var(--pf-text-muted)' }}>
                    暂无项目，点击上方按钮开启你的第一个 AI 交互原型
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
                      <div
                        key={p.id}
                        className="rounded-lg border overflow-hidden"
                        style={{
                          borderColor: active ? 'var(--pf-accent-border)' : 'var(--pf-border)',
                          backgroundColor: active ? 'var(--pf-bg-subtle)' : 'transparent',
                        }}
                      >
                        {/* Project Row */}
                        <div
                          onClick={() => {
                            if (isRenaming) return
                            onSelectProject(p.id)
                            setExpandedProjects((prev) => ({ ...prev, [p.id]: true }))
                          }}
                          className={`group px-2 py-2 transition cursor-pointer flex items-center justify-between gap-1.5 ${
                            active ? 'font-medium' : 'hover:opacity-95'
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
                                className="pf-input flex-1 min-w-0 px-2 py-1 text-xs"
                              />
                              <button
                                onClick={() => handleRenameSubmit(p.id)}
                                className="pf-btn-ghost p-1 cursor-pointer"
                                style={{ color: 'var(--pf-success-text)' }}
                              >
                                <Check className="w-3.5 h-3.5" />
                              </button>
                              <button
                                onClick={() => setRenamingId(null)}
                                className="pf-btn-ghost p-1 cursor-pointer"
                              >
                                <X className="w-3.5 h-3.5" />
                              </button>
                            </div>
                          ) : (
                            <>
                              <div className="flex items-center gap-1.5 min-w-0 flex-1">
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
                                  className="text-xs font-medium truncate"
                                  style={{ color: active ? 'var(--pf-text)' : 'var(--pf-text-secondary)' }}
                                >
                                  {p.name}
                                </span>
                              </div>

                              <div className="flex items-center gap-1 shrink-0" onClick={(e) => e.stopPropagation()}>
                                <div className="hidden group-hover:flex items-center gap-0.5">
                                  <button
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
                                    disabled={anyRunning}
                                    title={anyRunning ? 'AI 运行中禁止删除' : '删除项目'}
                                    onClick={() => {
                                      if (!anyRunning && window.confirm(`确定删除项目「${p.name}」及其所有页面和历史版本？`)) {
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
                                  className="text-[10px] font-mono tabular-nums px-1.5 py-0.5 rounded border"
                                  style={{
                                    backgroundColor: 'var(--pf-bg-panel)',
                                    borderColor: 'var(--pf-border)',
                                    color: 'var(--pf-text-muted)',
                                  }}
                                >
                                  {screenPages.length}页
                                </span>
                              </div>
                            </>
                          )}
                        </div>

                        {/* Expanded Page Tree */}
                        {isExpanded && (
                          <div
                            className="px-2 pb-2 pt-1 space-y-1 border-t"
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
                                  className={`group/pg pl-3 pr-2 py-1.5 rounded-md transition cursor-pointer flex items-center justify-between gap-1.5 ${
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
                                        onClick={() => handleRenamePageSubmit(pg.id)}
                                        className="pf-btn-ghost p-0.5 cursor-pointer"
                                        style={{ color: 'var(--pf-success-text)' }}
                                      >
                                        <Check className="w-3 h-3" />
                                      </button>
                                      <button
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
                                        className="flex items-center gap-1 shrink-0"
                                        onClick={(e) => e.stopPropagation()}
                                      >
                                        <div className="hidden group-hover/pg:flex items-center gap-0.5">
                                          <button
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
                                          className="text-[10px] font-mono tabular-nums px-1.5 py-0.2 rounded"
                                          style={{
                                            backgroundColor: 'var(--pf-bg-panel)',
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

                            {/* + 新建页面 inline form */}
                            {addingPageProjectId === p.id ? (
                              <form
                                onSubmit={(e) => handleCreatePageSubmit(e, p.id)}
                                className="pl-3 pr-1 pt-1 flex items-center gap-1"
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
                                className="pf-btn-ghost w-full pl-3 pr-2 py-1 rounded-md text-[11px] flex items-center gap-1.5 cursor-pointer"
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
                                  className={`pl-3 pr-2 py-1.5 rounded-md transition cursor-pointer flex items-center justify-between gap-1.5 ${
                                    active && activePage?.id === flowPage.id
                                      ? 'pf-btn-accent-soft font-medium'
                                      : 'pf-btn-ghost'
                                  }`}
                                >
                                  <div className="flex items-center gap-1.5 min-w-0 flex-1">
                                    <Link2
                                      className="w-3.5 h-3.5 shrink-0"
                                      style={{ color: 'var(--pf-accent)' }}
                                    />
                                    <span
                                      className="text-[11px] font-medium truncate"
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
                                    className="text-[10px] font-mono tabular-nums px-1.5 py-0.2 rounded shrink-0"
                                    style={{
                                      backgroundColor: 'var(--pf-bg-panel)',
                                      color: flowPage.is_running
                                        ? 'var(--pf-accent)'
                                        : flowPage.current_version > 0
                                          ? 'var(--pf-success-text)'
                                          : 'var(--pf-text-muted)',
                                    }}
                                  >
                                    {flowPage.is_running
                                      ? '装配中'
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
          )}

          {/* Drawer Content: VERSIONS (Scoped to Active Page) */}
          {activeNav === 'versions' && (
            <div className="flex-1 overflow-y-auto p-3 space-y-2">
              {!activePage || versions.length === 0 ? (
                <div className="py-10 text-center text-xs leading-relaxed" style={{ color: 'var(--pf-text-muted)' }}>
                  当前页面尚未产出版本快照。发送需求或导入已有 HTML 后，每次迭代都会保留不可变快照。
                </div>
              ) : (
                versions.map((v) => {
                  const viewing = v.version_num === selectedVersion
                  const isBaseline = v.version_num === activePage.baseline_version
                  const isLatest = v.version_num === activePage.current_version
                  return (
                    <div
                      key={v.id}
                      onClick={() => onSelectVersion(v.version_num)}
                      className={`p-3 transition cursor-pointer space-y-2 ${
                        viewing ? 'pf-btn-accent-soft' : 'pf-card-interactive'
                      }`}
                      style={{ borderRadius: 'var(--pf-radius-md)' }}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5">
                          <span className="text-xs font-mono font-semibold" style={{ color: 'var(--pf-text)' }}>
                            V{v.version_num}
                          </span>
                          {isLatest && (
                            <span className="pf-pill-success text-[10px] px-1.5 py-0.5 rounded">最新</span>
                          )}
                          {isBaseline && (
                            <span className="pf-btn-accent-soft text-[10px] px-1.5 py-0.5 rounded">基线</span>
                          )}
                        </div>
                        <span className="text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>
                          {new Date(v.created_at).toLocaleTimeString('zh-CN', {
                            hour: '2-digit',
                            minute: '2-digit',
                          })}
                        </span>
                      </div>
                      <p className="text-[11px] line-clamp-2 leading-relaxed" style={{ color: 'var(--pf-text-secondary)' }}>
                        {v.prompt_summary || '交互原型版本快照'}
                      </p>
                      <div className="flex items-center justify-between text-[10px]">
                        <span className="flex items-center gap-1" style={{ color: 'var(--pf-text-muted)' }}>
                          <Layers className="w-3 h-3" />
                          {v.has_external_assets ? `含 ${v.referenced_hashes.length} 个图元` : '纯离线单文件'}
                        </span>
                        {!isBaseline && (
                          <button
                            type="button"
                            disabled={activePage.is_running}
                            onClick={(e) => {
                              e.stopPropagation()
                              onSetBaseline(v.version_num)
                            }}
                            className="flex items-center gap-1 disabled:opacity-40 cursor-pointer font-medium"
                            style={{ color: 'var(--pf-warn-text)' }}
                          >
                            <Undo2 className="w-3 h-3" />
                            设为基线
                          </button>
                        )}
                      </div>
                    </div>
                  )
                })
              )}
            </div>
          )}

          {/* Drawer Content: QUICK SHARED ELEMENTS */}
          {activeNav === 'elements' && (
            <div className="flex-1 flex flex-col min-h-0">
              <div
                className="px-3 pt-2.5 pb-2 text-[11px] leading-relaxed border-b"
                style={{ borderColor: 'var(--pf-divider)', color: 'var(--pf-text-muted)' }}
              >
                {visionEnabled
                  ? '点击图元卡片即可快速挂载至本轮对话输入区。'
                  : '当前为纯文本模型，暂不支持图片图元挂载。'}
              </div>
              <div className="flex-1 overflow-y-auto p-2.5 space-y-2">
                {sharedElements.map((el) => {
                  const selected = attachedElementIds.includes(el.id)
                  return (
                    <button
                      key={el.id}
                      type="button"
                      disabled={!visionEnabled || !activeProject || isActiveBusy}
                      onClick={() => onToggleQuickElement(el)}
                      className={`w-full text-left p-2 transition flex items-center gap-2.5 cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed ${
                        selected ? 'pf-btn-accent-soft' : 'pf-card-interactive'
                      }`}
                      style={{ borderRadius: 'var(--pf-radius-md)' }}
                    >
                      <img
                        src={el.image_url}
                        alt={el.name}
                        className="w-12 h-9 rounded object-cover border shrink-0"
                        style={{ borderColor: 'var(--pf-border)', backgroundColor: 'var(--pf-bg-code)' }}
                      />
                      <div className="min-w-0 flex-1">
                        <div
                          className="text-xs font-medium truncate flex items-center justify-between gap-1"
                          style={{ color: 'var(--pf-text)' }}
                        >
                          <span className="truncate">{el.name}</span>
                          {selected && <Check className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--pf-accent)' }} />}
                        </div>
                        <div className="text-[10px] truncate mt-0.5" style={{ color: 'var(--pf-text-muted)' }}>
                          {el.category}
                        </div>
                      </div>
                    </button>
                  )
                })}
              </div>
              <div className="p-2.5 border-t shrink-0" style={{ borderColor: 'var(--pf-border)' }}>
                <button
                  type="button"
                  onClick={onOpenFullElements}
                  className="pf-btn w-full py-2 text-xs cursor-pointer"
                >
                  管理全员共享图元库 →
                </button>
              </div>
            </div>
          )}
        </aside>
      )}
    </div>
  )
}
