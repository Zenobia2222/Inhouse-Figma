import React, { useEffect, useRef, useState } from 'react'
import { showLegacySfs } from '../documentFeatures'
import {
  FileText,
  FileUp,
  FolderPlus,
  HelpCircle,
  Images,
  KeyRound,
  Layers,
  LayoutTemplate,
  LogOut,
  Moon,
  Move,
  PanelLeftClose,
  PanelLeftOpen,
  Play,
  Settings,
  SlidersHorizontal,
  Sparkles,
  Sun,
} from 'lucide-react'
import type {
  Project,
  ProjectPage,
  ShellTheme,
  UserApiKeyStatus,
  UserInfo,
  WorkspaceMode,
} from '../types'

interface TopBarProps {
  user: UserInfo
  projects: Project[]
  activeProject: Project | null
  activePage: ProjectPage | null
  byokStatus: UserApiKeyStatus | null
  shellTheme: ShellTheme
  sidebarOpen: boolean
  workspaceMode: WorkspaceMode
  pendingPatchCount?: number
  onChangeWorkspaceMode: (mode: WorkspaceMode) => void
  onToggleSidebar: () => void
  onSelectProject: (id: string) => void
  onSelectPage: (pageId: string) => void
  onCreateQuickProject: () => void
  onOpenDesignLibrary?: () => void
  onOpenImportHtml: () => void
  onOpenSfsGenerator: () => void
  onOpenHtmlStudio: () => void
  onOpenByokModal: () => void
  onOpenPromptModal: () => void
  onOpenShortcutsModal?: () => void
  onToggleTheme: () => void
  onLogout: () => void
}

export const TopBar: React.FC<TopBarProps> = ({
  user,
  projects,
  activeProject,
  activePage,
  byokStatus,
  shellTheme,
  sidebarOpen,
  workspaceMode,
  pendingPatchCount = 0,
  onChangeWorkspaceMode,
  onToggleSidebar,
  onSelectProject,
  onSelectPage,
  onCreateQuickProject,
  onOpenDesignLibrary,
  onOpenImportHtml,
  onOpenSfsGenerator,
  onOpenHtmlStudio,
  onOpenByokModal,
  onOpenPromptModal,
  onOpenShortcutsModal,
  onToggleTheme,
  onLogout,
}) => {
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [userOpen, setUserOpen] = useState(false)
  const settingsRef = useRef<HTMLDivElement | null>(null)
  const userRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    const close = (e: MouseEvent) => {
      const target = e.target as Node
      if (settingsRef.current && !settingsRef.current.contains(target)) setSettingsOpen(false)
      if (userRef.current && !userRef.current.contains(target)) setUserOpen(false)
    }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [])

  const isActiveBusy = Boolean(activePage?.is_running ?? activeProject?.is_running)
  const isFlowWorkbench = activePage?.page_type === 'flow'
  const isAssemblyScreen = activePage?.origin_kind === 'assembly'
  const editModeDisabled = isFlowWorkbench || isAssemblyScreen
  const keyConfigured = Boolean(byokStatus?.configured)
  const screenPages = (activeProject?.pages || []).filter((pg) => pg.page_type === 'screen')
  const flowPages = (activeProject?.pages || []).filter((pg) => pg.page_type === 'flow')

  return (
    <header
      className="pf-panel h-11 px-3 border-b grid grid-cols-[1fr_auto_1fr] items-center gap-3 shrink-0 select-none z-30"
      style={{ borderColor: 'var(--pf-border)' }}
    >
      {/* Left: Sidebar Toggle + Brand + Project / Page Breadcrumb */}
      <div className="flex items-center gap-2 min-w-0">
        <button
          type="button"
          onClick={onToggleSidebar}
          title={sidebarOpen ? '收起项目与页面栏' : '展开项目与页面栏'}
          className="pf-btn-ghost w-7 h-7 flex items-center justify-center cursor-pointer shrink-0"
        >
          {sidebarOpen ? (
            <PanelLeftClose className="w-4 h-4" />
          ) : (
            <PanelLeftOpen className="w-4 h-4" />
          )}
        </button>

        <div className="flex items-center gap-1.5 shrink-0">
          <span
            className="w-6 h-6 rounded-md flex items-center justify-center shrink-0"
            style={{ backgroundColor: 'var(--pf-primary-bg)', color: 'var(--pf-primary-text)' }}
          >
            <Sparkles className="w-3.5 h-3.5" />
          </span>
          <span className="text-xs font-semibold tracking-tight hidden sm:inline" style={{ color: 'var(--pf-text)' }}>
            ProtoForge
          </span>
        </div>

        <span className="h-4 w-px shrink-0" style={{ backgroundColor: 'var(--pf-border)' }} />

        {projects.length > 0 && activeProject ? (
          <div className="flex items-center gap-1.5 min-w-0">
            <div className="pf-btn flex items-center gap-1.5 px-2 h-7 min-w-0 max-w-[180px]">
              <span
                className={`w-1.5 h-1.5 rounded-full shrink-0 ${isActiveBusy ? 'animate-ping' : ''}`}
                style={{
                  backgroundColor: isActiveBusy
                    ? 'var(--pf-accent)'
                    : (activePage?.current_version ?? activeProject.current_version) > 0
                      ? 'var(--pf-success-text)'
                      : 'var(--pf-text-muted)',
                }}
              />
              <select
                value={activeProject.id}
                onChange={(e) => onSelectProject(e.target.value)}
                aria-label="切换项目"
                className="bg-transparent text-xs font-medium focus:outline-none truncate cursor-pointer pr-1 min-w-0"
                style={{ color: 'var(--pf-text)' }}
              >
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </div>

            {activePage && (
              <>
                <span className="text-xs select-none opacity-45" style={{ color: 'var(--pf-text-muted)' }}>
                  /
                </span>
                <div
                  className={`flex items-center gap-1.5 px-2 h-7 min-w-0 max-w-[200px] ${
                    activePage.page_type === 'flow' ? 'pf-btn-accent-soft' : 'pf-btn'
                  }`}
                >
                  <select
                    value={activePage.id}
                    onChange={(e) => onSelectPage(e.target.value)}
                    aria-label="切换页面"
                    className="bg-transparent text-xs font-medium focus:outline-none truncate cursor-pointer pr-1 min-w-0"
                    style={{
                      color: activePage.page_type === 'flow' ? 'var(--pf-accent-text)' : 'var(--pf-text)',
                    }}
                  >
                    {screenPages.map((pg) => (
                      <option key={pg.id} value={pg.id}>
                        {pg.origin_kind === 'assembly' ? '🔗 ' : ''}
                        {pg.name} {pg.current_version > 0 ? `(V${pg.current_version})` : '(草稿)'}
                      </option>
                    ))}
                    {flowPages.map((pg) => (
                      <option key={pg.id} value={pg.id}>
                        🧩 {pg.name === '联调原型' ? '装配工作台' : pg.name}
                      </option>
                    ))}
                  </select>
                </div>
              </>
            )}
          </div>
        ) : (
          <button
            type="button"
            onClick={onCreateQuickProject}
            className="pf-btn-accent-soft h-7 px-2.5 text-xs font-medium flex items-center gap-1.5 whitespace-nowrap cursor-pointer"
          >
            <FolderPlus className="w-3.5 h-3.5" />
            新建项目
          </button>
        )}
      </div>

      {/* Center: 3-Mode Studio Switcher ([ 交互定义 | 控件编辑 ] + divider + [ ▶ 演示 ]) */}
      <nav
        aria-label="工作台模式切换"
        className="inline-flex items-center gap-2 shrink-0"
      >
        <div className="pf-seg-track p-0.5 rounded-lg inline-flex items-center gap-0.5">
          {/* Define Mode */}
          <div className="relative group">
            <button
              type="button"
              onClick={() => onChangeWorkspaceMode('define')}
              className={`h-7 px-2.5 rounded-md text-xs inline-flex items-center gap-1.5 whitespace-nowrap cursor-pointer border transition ${
                workspaceMode === 'define' ? 'font-semibold shadow-2xs' : 'border-transparent pf-seg-idle'
              }`}
              style={
                workspaceMode === 'define'
                  ? {
                      backgroundColor: 'var(--pf-mode-define-bg)',
                      borderColor: 'var(--pf-mode-define-border)',
                      color: 'var(--pf-mode-define-text)',
                    }
                  : undefined
              }
            >
              <Layers className="w-3.5 h-3.5 shrink-0" />
              <span>交互定义</span>
            </button>
            <div
              role="tooltip"
              className="pf-popover pointer-events-none opacity-0 group-hover:opacity-100 transition-opacity duration-100 absolute top-full left-1/2 -translate-x-1/2 mt-2 z-50 w-60 px-2.5 py-2 rounded-lg text-[11px] leading-relaxed text-left shadow-xl"
            >
              <div className="font-semibold mb-0.5" style={{ color: 'var(--pf-mode-define-text)' }}>
                交互定义
              </div>
              <div style={{ color: 'var(--pf-text-secondary)' }}>
                AI 对话生成与修改交互；画布可正常试点击，左侧可查看并引用控件
              </div>
            </div>
          </div>

          {/* Edit Mode */}
          <div className="relative group">
            <button
              type="button"
              disabled={editModeDisabled}
              onClick={() => !editModeDisabled && onChangeWorkspaceMode('edit')}
              className={`h-7 px-2.5 rounded-md text-xs inline-flex items-center gap-1.5 whitespace-nowrap border transition ${
                editModeDisabled
                  ? 'border-transparent opacity-40 cursor-not-allowed'
                  : workspaceMode === 'edit'
                    ? 'font-semibold shadow-2xs cursor-pointer'
                    : 'border-transparent pf-seg-idle cursor-pointer'
              }`}
              style={
                !editModeDisabled && workspaceMode === 'edit'
                  ? {
                      backgroundColor: 'var(--pf-mode-edit-bg)',
                      borderColor: 'var(--pf-mode-edit-border)',
                      color: 'var(--pf-mode-edit-text)',
                    }
                  : undefined
              }
            >
              <Move className="w-3.5 h-3.5 shrink-0" />
              <span>控件编辑</span>
              {!editModeDisabled && pendingPatchCount > 0 && (
                <span
                  className="px-1.5 py-0.2 rounded-full text-[10px] font-mono leading-tight border"
                  style={{
                    backgroundColor: 'var(--pf-mode-edit-bg)',
                    borderColor: 'var(--pf-mode-edit-border)',
                    color: 'var(--pf-mode-edit-text)',
                  }}
                >
                  {pendingPatchCount}
                </span>
              )}
            </button>
            <div
              role="tooltip"
              className="pf-popover pointer-events-none opacity-0 group-hover:opacity-100 transition-opacity duration-100 absolute top-full left-1/2 -translate-x-1/2 mt-2 z-50 w-60 px-2.5 py-2 rounded-lg text-[11px] leading-relaxed text-left shadow-xl"
            >
              <div className="font-semibold mb-0.5" style={{ color: 'var(--pf-mode-edit-text)' }}>
                控件编辑
              </div>
              <div style={{ color: 'var(--pf-text-secondary)' }}>
                {isAssemblyScreen
                  ? '组合页仅编排跨页交互；如需微调单页视觉，请回到源页面修改后刷新快照'
                  : isFlowWorkbench
                    ? '装配工作台用于多页讨论与编排，单页样式请在源页面调整'
                    : '收起对话栏，专注拖拽位置、改文案及贴图/按钮/文本框互转'}
              </div>
            </div>
          </div>
        </div>

        <span className="h-4 w-px shrink-0" style={{ backgroundColor: 'var(--pf-border-strong)' }} />

        {/* Standalone Present Play Button */}
        <div className="relative group">
          <button
            type="button"
            disabled={isFlowWorkbench}
            onClick={() => !isFlowWorkbench && onChangeWorkspaceMode('present')}
            className={`h-7 px-3 rounded-lg text-xs inline-flex items-center gap-1.5 whitespace-nowrap border transition ${
              isFlowWorkbench
                ? 'opacity-40 cursor-not-allowed'
                : workspaceMode === 'present'
                  ? 'font-semibold shadow-2xs cursor-pointer'
                  : 'font-medium hover:opacity-90 cursor-pointer'
            }`}
            style={{
              backgroundColor: 'var(--pf-mode-present-bg)',
              borderColor: 'var(--pf-mode-present-border)',
              color: 'var(--pf-mode-present-text)',
            }}
          >
            <Play className="w-3.5 h-3.5 shrink-0 fill-current" />
            <span>演示</span>
          </button>
          <div
            role="tooltip"
            className="pf-popover pointer-events-none opacity-0 group-hover:opacity-100 transition-opacity duration-100 absolute top-full left-1/2 -translate-x-1/2 mt-2 z-50 w-60 px-2.5 py-2 rounded-lg text-[11px] leading-relaxed text-left shadow-xl"
          >
            <div className="font-semibold mb-0.5" style={{ color: 'var(--pf-mode-present-text)' }}>
              演示
            </div>
            <div style={{ color: 'var(--pf-text-secondary)' }}>
              {isFlowWorkbench
                ? '确认生成组合页后，可在新生成的页面中全屏演示多页交互'
                : '隐藏所有面板与工具栏，全屏沉浸展示 1920×1200 原型（Esc 退出）'}
            </div>
          </div>
        </div>
      </nav>

      {/* Right: Page Delivery Actions + Theme + Settings + User */}
      <div className="flex items-center justify-end gap-1.5 shrink-0">
        {onOpenDesignLibrary && (
          <button
            type="button"
            onClick={onOpenDesignLibrary}
            title="设计稿库"
            className="pf-btn hidden md:inline-flex h-7 px-2.5 text-xs items-center gap-1.5 whitespace-nowrap cursor-pointer"
          >
            <Images className="w-3.5 h-3.5" style={{ color: 'var(--pf-accent)' }} />
            设计稿库
          </button>
        )}

        <button
          type="button"
          disabled={!activeProject || isActiveBusy || editModeDisabled}
          onClick={onOpenImportHtml}
          title={
            editModeDisabled
              ? '组合页与装配工作台不支持直接导入 HTML，请在源页面导入'
              : '将已有单文件 HTML 导入当前页面'
          }
          className="pf-btn hidden md:inline-flex h-7 px-2.5 disabled:opacity-40 text-xs items-center gap-1.5 whitespace-nowrap cursor-pointer"
        >
          <FileUp className="w-3.5 h-3.5" style={{ color: 'var(--pf-accent)' }} />
          导入 HTML
        </button>

        {showLegacySfs && <button
          type="button"
          disabled={!activeProject || isActiveBusy}
          onClick={onOpenSfsGenerator}
          title="基于当前页面生成 SFS 草稿"
          className="pf-btn hidden md:inline-flex h-7 px-2.5 disabled:opacity-40 text-xs items-center gap-1.5 whitespace-nowrap cursor-pointer"
        >
          <FileText className="w-3.5 h-3.5" style={{ color: 'var(--pf-accent)' }} />
          生成 SFS
        </button>}

        <span className="h-4 w-px hidden md:block" style={{ backgroundColor: 'var(--pf-border)' }} />

        {onOpenShortcutsModal && (
          <button
            type="button"
            onClick={onOpenShortcutsModal}
            title="快捷键速查 (?)"
            aria-label="快捷键速查"
            className="pf-btn-ghost w-7 h-7 flex items-center justify-center cursor-pointer"
          >
            <HelpCircle className="w-3.5 h-3.5" />
          </button>
        )}

        <button
          type="button"
          onClick={onToggleTheme}
          title={shellTheme === 'dark' ? '切换浅色工作台' : '切换深色暗室'}
          className="pf-btn-ghost w-7 h-7 flex items-center justify-center cursor-pointer"
        >
          {shellTheme === 'dark' ? <Sun className="w-3.5 h-3.5" /> : <Moon className="w-3.5 h-3.5" />}
        </button>

        {/* Unified Settings Menu */}
        <div className="relative" ref={settingsRef}>
          <button
            type="button"
            onClick={() => setSettingsOpen((o) => !o)}
            title={keyConfigured ? '工作台设置（模型 / API Key / 提示词）' : '尚未配置个人 API Key，点击配置'}
            className={`h-7 px-2 text-xs flex items-center gap-1.5 cursor-pointer transition ${
              keyConfigured ? 'pf-btn' : 'pf-pill-warn animate-pulse'
            }`}
          >
            <Settings className="w-3.5 h-3.5 shrink-0" />
            <span className="hidden sm:inline">{keyConfigured ? '设置' : '配置 Key'}</span>
          </button>

          {settingsOpen && (
            <div className="pf-popover absolute right-0 top-9 w-52 py-1.5 z-50 text-xs">
              <button
                type="button"
                onClick={() => {
                  setSettingsOpen(false)
                  onOpenByokModal()
                }}
                className="w-full px-3 py-2 text-left flex items-center justify-between gap-2 hover:bg-[var(--pf-bg-card-hover)] cursor-pointer"
              >
                <span className="flex items-center gap-2">
                  <KeyRound className="w-3.5 h-3.5" style={{ color: 'var(--pf-accent)' }} />
                  模型与 API Key
                </span>
                <span
                  className="text-[10px] font-mono"
                  style={{ color: keyConfigured ? 'var(--pf-success-text)' : 'var(--pf-warn-text)' }}
                >
                  {keyConfigured ? '已配置' : '未配置'}
                </span>
              </button>
              <button
                type="button"
                onClick={() => {
                  setSettingsOpen(false)
                  onOpenPromptModal()
                }}
                className="w-full px-3 py-2 text-left flex items-center gap-2 hover:bg-[var(--pf-bg-card-hover)] cursor-pointer"
              >
                <SlidersHorizontal className="w-3.5 h-3.5" style={{ color: 'var(--pf-accent)' }} />
                提示词与生成规范
              </button>
              <button
                type="button"
                disabled={!activeProject || isActiveBusy}
                onClick={() => {
                  setSettingsOpen(false)
                  onOpenHtmlStudio()
                }}
                className="w-full px-3 py-2 text-left flex items-center gap-2 hover:bg-[var(--pf-bg-card-hover)] disabled:opacity-40 cursor-pointer"
              >
                <LayoutTemplate className="w-3.5 h-3.5" style={{ color: 'var(--pf-accent)' }} />
                HTML 原型工作台
              </button>
              <div className="my-1 border-t md:hidden" style={{ borderColor: 'var(--pf-divider)' }} />
              <button
                type="button"
                disabled={!activeProject || isActiveBusy}
                onClick={() => {
                  setSettingsOpen(false)
                  onOpenImportHtml()
                }}
                className="w-full px-3 py-2 text-left flex md:hidden items-center gap-2 hover:bg-[var(--pf-bg-card-hover)] disabled:opacity-40 cursor-pointer"
              >
                <FileUp className="w-3.5 h-3.5" />
                导入 HTML
              </button>
              {showLegacySfs && <button
                type="button"
                disabled={!activeProject || isActiveBusy}
                onClick={() => {
                  setSettingsOpen(false)
                  onOpenSfsGenerator()
                }}
                className="w-full px-3 py-2 text-left flex md:hidden items-center gap-2 hover:bg-[var(--pf-bg-card-hover)] disabled:opacity-40 cursor-pointer"
              >
                <FileText className="w-3.5 h-3.5" />
                生成 SFS
              </button>}
            </div>
          )}
        </div>

        {/* User Avatar Menu */}
        <div className="relative" ref={userRef}>
          <button
            type="button"
            onClick={() => setUserOpen((o) => !o)}
            title={`${user.display_name} (${user.ldap_username})`}
            className="pf-btn w-7 h-7 flex items-center justify-center text-[11px] font-semibold cursor-pointer"
          >
            {(user.display_name || user.ldap_username || 'U').slice(0, 1).toUpperCase()}
          </button>

          {userOpen && (
            <div className="pf-popover absolute right-0 top-9 w-48 py-1.5 z-50 text-xs">
              <div className="px-3 py-2 border-b" style={{ borderColor: 'var(--pf-divider)' }}>
                <div className="font-medium truncate" style={{ color: 'var(--pf-text)' }}>
                  {user.display_name}
                </div>
                <div className="text-[11px] font-mono truncate" style={{ color: 'var(--pf-text-muted)' }}>
                  {user.ldap_username}
                </div>
              </div>
              <button
                type="button"
                onClick={() => {
                  setUserOpen(false)
                  onLogout()
                }}
                className="w-full px-3 py-2 text-left flex items-center gap-2 hover:bg-[var(--pf-bg-card-hover)] cursor-pointer"
                style={{ color: 'var(--pf-danger-text)' }}
              >
                <LogOut className="w-3.5 h-3.5" />
                退出登录
              </button>
            </div>
          )}
        </div>
      </div>
    </header>
  )
}
