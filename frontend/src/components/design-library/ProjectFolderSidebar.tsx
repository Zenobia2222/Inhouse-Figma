import React from 'react'
import { AlertCircle, ChevronRight, Folder, FolderPlus, Pencil, Plus, RefreshCw, Trash2 } from 'lucide-react'
import type { DesignLibraryFolder, DesignLibraryProject } from '../../types'

interface ProjectFolderSidebarProps {
  projects: DesignLibraryProject[]
  selectedProjectId: string | null
  folders: DesignLibraryFolder[]
  foldersError: string | null
  folderFilter: 'all' | 'uncategorized' | string
  onSelectProject: (projectId: string) => void
  onSelectFolderFilter: (filter: 'all' | 'uncategorized' | string) => void
  onCreateProject: () => void
  onRenameProject: (project: DesignLibraryProject) => void
  onDeleteProject: (project: DesignLibraryProject) => void
  onCreateFolder: () => void
  onRenameFolder: (folder: DesignLibraryFolder) => void
  onDeleteFolder: (folder: DesignLibraryFolder) => void
  onRetryFolders: () => void
}

export const ProjectFolderSidebar: React.FC<ProjectFolderSidebarProps> = ({
  projects,
  selectedProjectId,
  folders,
  foldersError,
  folderFilter,
  onSelectProject,
  onSelectFolderFilter,
  onCreateProject,
  onRenameProject,
  onDeleteProject,
  onCreateFolder,
  onRenameFolder,
  onDeleteFolder,
  onRetryFolders,
}) => {
  return (
    <aside
      className="border-r flex flex-col min-h-0"
      style={{ borderColor: 'var(--pf-border)', backgroundColor: 'var(--pf-bg-subtle)' }}
    >
      <div
        className="px-3 py-2.5 border-b flex items-center justify-between text-xs font-medium"
        style={{ borderColor: 'var(--pf-divider)' }}
      >
        <span style={{ color: 'var(--pf-text-secondary)' }}>共享项目</span>
        <button
          type="button"
          onClick={onCreateProject}
          className="pf-btn px-2 py-0.5 text-[11px] inline-flex items-center gap-1 cursor-pointer"
        >
          <Plus className="w-3 h-3" /> 新建
        </button>
      </div>

      <div className="overflow-y-auto flex-1 p-2 space-y-1 text-xs">
        {projects.length === 0 ? (
          <div className="p-4 text-[11px] text-center space-y-2" style={{ color: 'var(--pf-text-muted)' }}>
            <p>暂无共享项目</p>
            <button
              type="button"
              onClick={onCreateProject}
              className="pf-btn-primary px-2.5 py-1 text-[11px] inline-flex items-center gap-1 cursor-pointer"
            >
              <Plus className="w-3 h-3" /> 创建首个项目
            </button>
          </div>
        ) : (
          projects.map((p) => {
            const active = p.id === selectedProjectId
            return (
              <div key={p.id}>
                <div
                  onClick={() => onSelectProject(p.id)}
                  className={`group flex items-center justify-between gap-1 px-2 py-1.5 rounded-lg cursor-pointer transition ${
                    active ? 'font-medium' : 'hover:bg-[var(--pf-bg-card-hover)]'
                  }`}
                  style={
                    active
                      ? { backgroundColor: 'var(--pf-bg-card)', color: 'var(--pf-text)', boxShadow: '0 1px 2px rgba(0,0,0,0.06)' }
                      : { color: 'var(--pf-text-secondary)' }
                  }
                >
                  <span className="truncate flex items-center gap-1.5">
                    <ChevronRight
                      className={`w-3 h-3 shrink-0 transition-transform ${active ? 'rotate-90' : ''}`}
                      style={{ color: 'var(--pf-text-muted)' }}
                    />
                    <span className="truncate">{p.name}</span>
                  </span>
                  <div className="flex items-center gap-1 shrink-0">
                    <span className="text-[10px] font-mono opacity-60 group-hover:hidden">{p.asset_count}</span>
                    <div
                      className="hidden group-hover:flex items-center gap-0.5 shrink-0"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <button
                        type="button"
                        onClick={() => onRenameProject(p)}
                        title="重命名项目"
                        className="p-0.5 rounded hover:bg-black/10 cursor-pointer"
                      >
                        <Pencil className="w-3 h-3" />
                      </button>
                      <button
                        type="button"
                        onClick={() => onDeleteProject(p)}
                        title="删除项目"
                        className="p-0.5 rounded hover:bg-red-500/15 text-red-400 cursor-pointer"
                      >
                        <Trash2 className="w-3 h-3" />
                      </button>
                    </div>
                  </div>
                </div>

                {active && (
                  <div
                    className="ml-3.5 mt-1 pl-2 border-l space-y-0.5"
                    style={{ borderColor: 'var(--pf-divider)' }}
                  >
                    <div
                      className="flex items-center justify-between px-2 py-1 text-[10px]"
                      style={{ color: 'var(--pf-text-muted)' }}
                    >
                      <span>文件夹</span>
                      <button
                        type="button"
                        onClick={onCreateFolder}
                        className="hover:underline inline-flex items-center gap-0.5 cursor-pointer"
                        style={{ color: 'var(--pf-accent)' }}
                      >
                        <FolderPlus className="w-3 h-3" /> 新建
                      </button>
                    </div>

                    <button
                      type="button"
                      onClick={() => onSelectFolderFilter('all')}
                      className={`w-full text-left px-2 py-1 rounded-md text-[11px] flex items-center justify-between gap-1.5 cursor-pointer transition ${
                        folderFilter === 'all' ? 'pf-btn-accent-soft font-medium' : 'hover:bg-[var(--pf-bg-card-hover)]'
                      }`}
                    >
                      <span className="truncate">全部设计稿</span>
                      <span className="text-[10px] font-mono opacity-65">{p.asset_count}</span>
                    </button>

                    <button
                      type="button"
                      onClick={() => onSelectFolderFilter('uncategorized')}
                      className={`w-full text-left px-2 py-1 rounded-md text-[11px] flex items-center gap-1.5 cursor-pointer transition ${
                        folderFilter === 'uncategorized'
                          ? 'pf-btn-accent-soft font-medium'
                          : 'hover:bg-[var(--pf-bg-card-hover)]'
                      }`}
                    >
                      <Folder className="w-3 h-3 opacity-60 shrink-0" />
                      <span className="truncate">未分类</span>
                    </button>

                    {foldersError ? (
                      <div
                        className="mt-1 px-2 py-1.5 rounded-md text-[10px] flex items-center justify-between gap-1 border"
                        style={{
                          borderColor: 'var(--pf-danger-border)',
                          backgroundColor: 'var(--pf-danger-bg)',
                          color: 'var(--pf-danger-text)',
                        }}
                      >
                        <span className="inline-flex items-center gap-1 truncate">
                          <AlertCircle className="w-3 h-3 shrink-0" />
                          文件夹加载失败
                        </span>
                        <button
                          type="button"
                          onClick={onRetryFolders}
                          className="inline-flex items-center gap-0.5 underline shrink-0 cursor-pointer"
                        >
                          <RefreshCw className="w-2.5 h-2.5" /> 重试
                        </button>
                      </div>
                    ) : (
                      folders.map((f) => {
                        const fActive = folderFilter === f.id
                        return (
                          <div
                            key={f.id}
                            onClick={() => onSelectFolderFilter(f.id)}
                            className={`group px-2 py-1 rounded-md text-[11px] flex items-center justify-between gap-1 cursor-pointer transition ${
                              fActive ? 'pf-btn-accent-soft font-medium' : 'hover:bg-[var(--pf-bg-card-hover)]'
                            }`}
                          >
                            <span className="truncate flex items-center gap-1.5">
                              <Folder className="w-3 h-3 shrink-0 opacity-75" />
                              <span className="truncate">{f.name}</span>
                            </span>
                            <div className="flex items-center gap-1 shrink-0">
                              <span className="text-[10px] font-mono opacity-60 group-hover:hidden">{f.asset_count}</span>
                              <span
                                className="hidden group-hover:flex items-center gap-0.5"
                                onClick={(e) => e.stopPropagation()}
                              >
                                <button
                                  type="button"
                                  onClick={() => onRenameFolder(f)}
                                  title="重命名文件夹"
                                  className="p-0.5 rounded hover:bg-black/10 cursor-pointer"
                                >
                                  <Pencil className="w-2.5 h-2.5" />
                                </button>
                                <button
                                  type="button"
                                  onClick={() => onDeleteFolder(f)}
                                  title="删除文件夹"
                                  className="p-0.5 rounded hover:bg-red-500/15 text-red-400 cursor-pointer"
                                >
                                  <Trash2 className="w-2.5 h-2.5" />
                                </button>
                              </span>
                            </div>
                          </div>
                        )
                      })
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
