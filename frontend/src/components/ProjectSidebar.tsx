import React, { useState } from 'react'
import {
  AlertTriangle,
  Blocks,
  Check,
  ChevronLeft,
  ChevronRight,
  Cpu,
  FolderKanban,
  LogOut,
  Pencil,
  Plus,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react'
import type { ModelConfig, Project, UserInfo } from '../types'

interface ProjectSidebarProps {
  user: UserInfo
  projects: Project[]
  activeProjectId: string | null
  modelConfig: ModelConfig | null
  collapsed: boolean
  onToggleCollapse: () => void
  onSelectProject: (id: string) => void
  onCreateProject: (name: string) => Promise<void>
  onRenameProject: (id: string, name: string) => Promise<void>
  onDeleteProject: (id: string) => Promise<void>
  onOpenElements: () => void
  onOpenModelConfig: () => void
  onLogout: () => void
}

export const ProjectSidebar: React.FC<ProjectSidebarProps> = ({
  user,
  projects,
  activeProjectId,
  modelConfig,
  collapsed,
  onToggleCollapse,
  onSelectProject,
  onCreateProject,
  onRenameProject,
  onDeleteProject,
  onOpenElements,
  onOpenModelConfig,
  onLogout,
}) => {
  const [creating, setCreating] = useState(false)
  const [newName, setNewName] = useState('')
  const [renamingId, setRenamingId] = useState<string | null>(null)
  const [renameText, setRenameText] = useState('')

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!newName.trim()) return
    await onCreateProject(newName.trim())
    setNewName('')
    setCreating(false)
  }

  const handleRenameSubmit = async (id: string) => {
    if (!renameText.trim()) {
      setRenamingId(null)
      return
    }
    await onRenameProject(id, renameText.trim())
    setRenamingId(null)
  }

  if (collapsed) {
    return (
      <aside className="w-14 shrink-0 bg-[#0b0e16] border-r border-white/[0.07] flex flex-col items-center py-3 justify-between select-none">
        <div className="flex flex-col items-center gap-3">
          <button
            onClick={onToggleCollapse}
            title="展开个人空间"
            className="w-9 h-9 rounded-xl bg-gradient-to-br from-indigo-500 to-violet-600 flex items-center justify-center shadow-lg shadow-indigo-500/20 cursor-pointer hover:brightness-110 transition"
          >
            <Sparkles className="w-4 h-4 text-white" />
          </button>
          <button
            onClick={onToggleCollapse}
            title="展开侧栏"
            className="w-8 h-8 rounded-lg text-slate-400 hover:text-white hover:bg-white/[0.06] flex items-center justify-center transition cursor-pointer"
          >
            <ChevronRight className="w-4 h-4" />
          </button>
          <button
            onClick={() => {
              onToggleCollapse()
              setCreating(true)
            }}
            title="新建项目"
            className="w-8 h-8 rounded-lg bg-indigo-500/15 text-indigo-300 border border-indigo-400/25 hover:bg-indigo-500/25 flex items-center justify-center transition cursor-pointer"
          >
            <Plus className="w-4 h-4" />
          </button>
        </div>

        <div className="flex flex-col items-center gap-2">
          <button
            onClick={onOpenElements}
            title="共享图元库"
            className="w-9 h-9 rounded-lg text-slate-400 hover:text-indigo-200 hover:bg-white/[0.06] flex items-center justify-center transition cursor-pointer"
          >
            <Blocks className="w-4 h-4" />
          </button>
          <button
            onClick={onOpenModelConfig}
            title="模型配置"
            className="relative w-9 h-9 rounded-lg text-slate-400 hover:text-indigo-200 hover:bg-white/[0.06] flex items-center justify-center transition cursor-pointer"
          >
            <Cpu className="w-4 h-4" />
            {modelConfig && !modelConfig.supports_vision && (
              <span className="w-2 h-2 rounded-full bg-amber-400 absolute top-1.5 right-1.5" />
            )}
          </button>
          <button
            onClick={onLogout}
            title={`退出登录 (${user.ldap_username})`}
            className="w-9 h-9 rounded-lg text-slate-500 hover:text-rose-300 hover:bg-rose-500/10 flex items-center justify-center transition cursor-pointer"
          >
            <LogOut className="w-4 h-4" />
          </button>
        </div>
      </aside>
    )
  }

  return (
    <aside className="w-64 shrink-0 bg-[#0b0e16] border-r border-white/[0.07] flex flex-col select-none">
      {/* Header Brand */}
      <div className="h-14 px-4 flex items-center justify-between border-b border-white/[0.06]">
        <div className="flex items-center gap-2.5 min-w-0">
          <div className="w-8 h-8 rounded-lg bg-gradient-to-br from-indigo-500 via-violet-500 to-cyan-400 flex items-center justify-center shadow-md shadow-indigo-500/20 shrink-0">
            <Sparkles className="w-4 h-4 text-white" />
          </div>
          <div className="min-w-0">
            <div className="text-sm font-semibold text-white tracking-tight truncate">ProtoForge</div>
            <div className="text-[10px] text-slate-400 truncate">AI 交互原型工作台</div>
          </div>
        </div>
        <button
          onClick={onToggleCollapse}
          title="收起侧栏"
          className="p-1.5 rounded-lg text-slate-500 hover:text-slate-200 hover:bg-white/[0.06] transition cursor-pointer"
        >
          <ChevronLeft className="w-4 h-4" />
        </button>
      </div>

      {/* New Project Action */}
      <div className="p-3">
        {!creating ? (
          <button
            onClick={() => setCreating(true)}
            className="w-full py-2 px-3 rounded-xl bg-gradient-to-r from-indigo-500/90 to-violet-500/90 hover:from-indigo-400 hover:to-violet-400 text-white text-xs font-medium shadow-md shadow-indigo-500/15 flex items-center justify-center gap-1.5 transition cursor-pointer"
          >
            <Plus className="w-3.5 h-3.5" />
            新建原型项目
          </button>
        ) : (
          <form onSubmit={handleCreate} className="space-y-2 p-2.5 rounded-xl bg-[#111624] border border-indigo-400/35">
            <input
              autoFocus
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              placeholder="输入项目名称..."
              maxLength={60}
              className="w-full px-2.5 py-1.5 rounded-lg bg-[#090c14] border border-white/10 text-xs text-white placeholder:text-slate-500 focus:outline-none focus:border-indigo-400"
            />
            <div className="flex items-center justify-end gap-1.5">
              <button
                type="button"
                onClick={() => {
                  setCreating(false)
                  setNewName('')
                }}
                className="px-2 py-1 rounded-md text-[11px] text-slate-400 hover:text-white hover:bg-white/5 cursor-pointer"
              >
                取消
              </button>
              <button
                type="submit"
                className="px-2.5 py-1 rounded-md text-[11px] bg-indigo-500 hover:bg-indigo-400 text-white font-medium cursor-pointer"
              >
                创建
              </button>
            </div>
          </form>
        )}
      </div>

      {/* Project List */}
      <div className="px-3 pb-1.5 flex items-center justify-between text-[11px] text-slate-500 font-medium">
        <span className="flex items-center gap-1.5">
          <FolderKanban className="w-3.5 h-3.5" />
          个人项目空间
        </span>
        <span className="font-mono tabular-nums">{projects.length}</span>
      </div>

      <div className="flex-1 overflow-y-auto px-2.5 space-y-1">
        {projects.length === 0 ? (
          <div className="px-3 py-8 text-center text-xs text-slate-500">
            暂无项目，点击上方按钮开启第一个 AI 原型
          </div>
        ) : (
          projects.map((p) => {
            const active = p.id === activeProjectId
            const isRenaming = renamingId === p.id
            return (
              <div
                key={p.id}
                onClick={() => !isRenaming && onSelectProject(p.id)}
                className={`group relative rounded-xl px-3 py-2.5 transition cursor-pointer border ${
                  active
                    ? 'bg-indigo-500/12 border-indigo-400/30 text-white shadow-sm'
                    : 'bg-transparent border-transparent hover:bg-white/[0.04] text-slate-300'
                }`}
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
                      className="flex-1 min-w-0 px-2 py-1 rounded bg-[#090c14] border border-indigo-400/60 text-xs text-white focus:outline-none"
                    />
                    <button
                      onClick={() => handleRenameSubmit(p.id)}
                      className="p-1 text-emerald-400 hover:bg-emerald-500/10 rounded cursor-pointer"
                    >
                      <Check className="w-3.5 h-3.5" />
                    </button>
                    <button
                      onClick={() => setRenamingId(null)}
                      className="p-1 text-slate-400 hover:bg-white/5 rounded cursor-pointer"
                    >
                      <X className="w-3.5 h-3.5" />
                    </button>
                  </div>
                ) : (
                  <>
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2 min-w-0">
                        {p.is_running ? (
                          <span
                            title="AI 运行中"
                            className="w-2 h-2 rounded-full bg-cyan-400 animate-ping shrink-0"
                          />
                        ) : (
                          <span
                            className={`w-1.5 h-1.5 rounded-full shrink-0 ${
                              active ? 'bg-indigo-400' : 'bg-slate-600'
                            }`}
                          />
                        )}
                        <span className="text-xs font-medium truncate">{p.name}</span>
                      </div>
                      <span
                        className={`text-[10px] font-mono tabular-nums px-1.5 py-0.5 rounded-md shrink-0 ${
                          p.current_version > 0
                            ? 'bg-white/[0.07] text-indigo-200'
                            : 'bg-white/[0.04] text-slate-500'
                        }`}
                      >
                        {p.current_version > 0 ? `V${p.current_version}` : '草稿'}
                      </span>
                    </div>

                    <div className="mt-1.5 flex items-center justify-between text-[10px] text-slate-500">
                      <span>
                        {p.is_running
                          ? 'AI 生成中...'
                          : p.pending_revert_note
                            ? `基线 V${p.baseline_version}`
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
                          title="重命名项目"
                          onClick={() => {
                            setRenamingId(p.id)
                            setRenameText(p.name)
                          }}
                          className="p-1 rounded hover:bg-white/10 text-slate-400 hover:text-white cursor-pointer"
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
                          className={`p-1 rounded transition ${
                            p.is_running
                              ? 'text-slate-600 cursor-not-allowed'
                              : 'hover:bg-rose-500/15 text-slate-400 hover:text-rose-300 cursor-pointer'
                          }`}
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

      {/* Bottom Tools & User Info */}
      <div className="p-2.5 border-t border-white/[0.06] space-y-1.5">
        <button
          onClick={onOpenElements}
          className="w-full px-3 py-2 rounded-xl text-xs text-slate-300 hover:text-white hover:bg-white/[0.06] flex items-center justify-between transition cursor-pointer"
        >
          <span className="flex items-center gap-2">
            <Blocks className="w-4 h-4 text-indigo-400" />
            共享图元资源库
          </span>
          <span className="text-[10px] text-slate-500">全员共享</span>
        </button>

        <button
          onClick={onOpenModelConfig}
          className="w-full px-3 py-2 rounded-xl text-xs text-slate-300 hover:text-white hover:bg-white/[0.06] flex items-center justify-between transition cursor-pointer"
        >
          <span className="flex items-center gap-2 min-w-0">
            <Cpu className="w-4 h-4 text-cyan-400 shrink-0" />
            <span className="truncate">{modelConfig?.model_name || '模型与引擎配置'}</span>
          </span>
          {modelConfig && !modelConfig.supports_vision ? (
            <span
              title="当前为纯文本模型，不支持图片图元"
              className="flex items-center gap-1 text-[10px] px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-300 border border-amber-500/30 shrink-0"
            >
              <AlertTriangle className="w-2.5 h-2.5" />
              纯文本
            </span>
          ) : (
            <span className="text-[10px] px-1.5 py-0.5 rounded bg-emerald-500/10 text-emerald-300 border border-emerald-500/20 shrink-0">
              Vision
            </span>
          )}
        </button>

        <div className="pt-1.5 mt-1 border-t border-white/[0.06] flex items-center justify-between px-2 py-1">
          <div className="flex items-center gap-2 min-w-0">
            <div className="w-7 h-7 rounded-lg bg-indigo-500/20 border border-indigo-400/30 text-indigo-200 text-xs font-semibold flex items-center justify-center uppercase shrink-0">
              {user.ldap_username.slice(0, 2)}
            </div>
            <div className="min-w-0">
              <div className="text-xs font-medium text-slate-200 truncate">{user.display_name}</div>
              <div className="text-[10px] font-mono text-slate-500 truncate">LDAP: {user.ldap_username}</div>
            </div>
          </div>
          <button
            onClick={onLogout}
            title="退出登录"
            className="p-1.5 rounded-lg text-slate-500 hover:text-rose-300 hover:bg-rose-500/10 transition cursor-pointer"
          >
            <LogOut className="w-4 h-4" />
          </button>
        </div>
      </div>
    </aside>
  )
}
