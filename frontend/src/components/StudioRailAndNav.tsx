import React, { useState } from 'react'
import {
  Blocks,
  Check,
  FileText,
  FileUp,
  FolderKanban,
  History,
  KeyRound,
  Layers,
  Pencil,
  Plus,
  Trash2,
  Undo2,
  X,
} from 'lucide-react'
import type { Project, ProjectVersion, SharedElement } from '../types'

export type NavTab = 'projects' | 'versions' | 'elements' | null

interface StudioRailAndNavProps {
  activeNav: NavTab
  projects: Project[]
  activeProject: Project | null
  versions: ProjectVersion[]
  selectedVersion: number | null
  sharedElements: SharedElement[]
  attachedElementIds: string[]
  createFormOpen: boolean
  onSetCreateFormOpen: (open: boolean) => void
  onToggleNav: (tab: Exclude<NavTab, null>) => void
  onSelectProject: (id: string) => void
  onCreateProject: (name: string) => Promise<void>
  onRenameProject: (id: string, name: string) => Promise<void>
  onDeleteProject: (id: string) => Promise<void>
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
  versions,
  selectedVersion,
  sharedElements,
  attachedElementIds,
  createFormOpen,
  onSetCreateFormOpen,
  onToggleNav,
  onSelectProject,
  onCreateProject,
  onRenameProject,
  onDeleteProject,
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
  const visionEnabled = true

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
            disabled={!activeProject || activeProject.is_running}
            onClick={onOpenImportHtml}
            title="导入已有 HTML"
            className="pf-btn-ghost w-10 h-10 flex flex-col items-center justify-center gap-0.5 text-[10px] disabled:opacity-35 cursor-pointer"
          >
            <FileUp className="w-4 h-4" />
            <span>导入</span>
          </button>
          <button
            type="button"
            disabled={!activeProject || activeProject.is_running}
            onClick={onOpenSfsGenerator}
            title="生成 SFS 文档"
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
          className="pf-panel w-[260px] border-r flex flex-col min-h-0"
          style={{ borderColor: 'var(--pf-border)' }}
        >
          {/* Drawer Header */}
          <div
            className="h-11 px-3.5 border-b flex items-center justify-between shrink-0"
            style={{ borderColor: 'var(--pf-border)' }}
          >
            <span className="text-xs font-semibold flex items-center gap-1.5" style={{ color: 'var(--pf-text)' }}>
              {activeNav === 'projects' && '个人项目空间'}
              {activeNav === 'versions' && '线性版本快照'}
              {activeNav === 'elements' && '快捷图元库'}
            </span>
            <button
              type="button"
              onClick={() => onToggleNav(activeNav)}
              title="收起面板"
              className="pf-btn-ghost p-1 cursor-pointer"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>

          {/* Drawer Content: PROJECTS */}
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

              <div className="flex-1 overflow-y-auto px-2.5 pb-3 space-y-1">
                {projects.length === 0 ? (
                  <div className="px-3 py-10 text-center text-xs leading-relaxed" style={{ color: 'var(--pf-text-muted)' }}>
                    暂无项目，点击上方按钮开启你的第一个 AI 交互原型
                  </div>
                ) : (
                  projects.map((p) => {
                    const active = p.id === activeProject?.id
                    const isRenaming = renamingId === p.id
                    return (
                      <div
                        key={p.id}
                        onClick={() => !isRenaming && onSelectProject(p.id)}
                        className={`group px-3 py-2.5 transition cursor-pointer border ${
                          active ? 'pf-btn-accent-soft' : 'pf-btn-ghost'
                        }`}
                        style={{ borderRadius: 'var(--pf-radius-md)' }}
                      >
                        {isRenaming ? (
                          <div className="flex items-center gap-1" onClick={(e) => e.stopPropagation()}>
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
                            <div className="flex items-center justify-between gap-2">
                              <div className="flex items-center gap-2 min-w-0">
                                <span
                                  className={`w-1.5 h-1.5 rounded-full shrink-0 ${p.is_running ? 'animate-ping' : ''}`}
                                  style={{
                                    backgroundColor: p.is_running || active
                                      ? 'var(--pf-accent)'
                                      : 'var(--pf-text-muted)',
                                  }}
                                />
                                <span
                                  className="text-xs font-medium truncate"
                                  style={{ color: active ? 'var(--pf-text)' : 'var(--pf-text-secondary)' }}
                                >
                                  {p.name}
                                </span>
                              </div>
                              <span
                                className="text-[10px] font-mono tabular-nums px-1.5 py-0.5 rounded border shrink-0"
                                style={{
                                  backgroundColor: 'var(--pf-bg-subtle)',
                                  borderColor: 'var(--pf-border)',
                                  color: p.current_version > 0 ? 'var(--pf-accent-text)' : 'var(--pf-text-muted)',
                                }}
                              >
                                {p.current_version > 0 ? `V${p.current_version}` : '草稿'}
                              </span>
                            </div>

                            <div className="mt-1.5 flex items-center justify-between text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>
                              <span>
                                {p.is_running
                                  ? 'AI 生成中...'
                                  : p.pending_revert_note
                                    ? `已回滚至 V${p.baseline_version}`
                                    : new Date(p.updated_at).toLocaleDateString('zh-CN', {
                                        month: '2-digit',
                                        day: '2-digit',
                                        hour: '2-digit',
                                        minute: '2-digit',
                                      })}
                              </span>
                              <div
                                className="flex items-center gap-0.5 opacity-0 group-hover:opacity-100 transition"
                                onClick={(e) => e.stopPropagation()}
                              >
                                <button
                                  title="重命名"
                                  onClick={() => {
                                    setRenamingId(p.id)
                                    setRenameText(p.name)
                                  }}
                                  className="pf-btn-ghost p-1 cursor-pointer"
                                >
                                  <Pencil className="w-3 h-3" />
                                </button>
                                <button
                                  disabled={p.is_running}
                                  title={p.is_running ? 'AI 运行中禁止删除' : '删除项目'}
                                  onClick={() => {
                                    if (!p.is_running && window.confirm(`确定删除项目「${p.name}」及其所有历史版本？`)) {
                                      onDeleteProject(p.id)
                                    }
                                  }}
                                  className="pf-btn-ghost p-1 disabled:opacity-35 cursor-pointer"
                                  style={{ color: p.is_running ? undefined : 'var(--pf-danger-text)' }}
                                >
                                  <Trash2 className="w-3 h-3" />
                                </button>
                              </div>
                            </div>
                          </>
                        )}
                      </div>
                    )
                  })
                )}
              </div>
            </div>
          )}

          {/* Drawer Content: VERSIONS */}
          {activeNav === 'versions' && (
            <div className="flex-1 overflow-y-auto p-3 space-y-2">
              {!activeProject || versions.length === 0 ? (
                <div className="py-10 text-center text-xs leading-relaxed" style={{ color: 'var(--pf-text-muted)' }}>
                  当前项目尚未产出版本快照。发送需求或导入已有 HTML 后，每次迭代都会保留不可变快照。
                </div>
              ) : (
                versions.map((v) => {
                  const viewing = v.version_num === selectedVersion
                  const isBaseline = v.version_num === activeProject.baseline_version
                  const isLatest = v.version_num === activeProject.current_version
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
                            disabled={activeProject.is_running}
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
                      disabled={!visionEnabled || !activeProject || activeProject.is_running}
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
