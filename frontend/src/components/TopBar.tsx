import React, { useEffect, useRef, useState } from 'react'
import {
  Blocks,
  Check,
  ChevronDown,
  FileText,
  FileUp,
  FolderPlus,
  KeyRound,
  LayoutTemplate,
  Lock,
  LogOut,
  Menu,
  PanelRightClose,
  PanelRightOpen,
  Sparkles,
} from 'lucide-react'
import { getShellArchetypeMeta, SHELL_ARCHETYPES, SHELL_THEMES } from '../themes'
import type {
  Project,
  ProjectPage,
  RuntimeConfig,
  ShellLayout,
  ShellTheme,
  UserApiKeyStatus,
  UserInfo,
} from '../types'

interface TopBarProps {
  user: UserInfo
  projects: Project[]
  activeProject: Project | null
  activePage?: ProjectPage | null
  runtimeConfig: RuntimeConfig | null
  byokStatus: UserApiKeyStatus | null
  shellLayout: ShellLayout
  shellTheme: ShellTheme
  focusMode: boolean
  onSelectProject: (id: string) => void
  onSelectPage?: (pageId: string) => void
  onCreateQuickProject: () => void
  onOpenImportHtml: () => void
  onOpenSfsGenerator: () => void
  onOpenElements: () => void
  onOpenPromptModal: () => void
  onOpenByokModal: () => void
  onSelectArchetype: (layout: ShellLayout) => void
  onSelectShellTheme: (theme: ShellTheme) => void
  onToggleFocusMode: () => void
  onLogout: () => void
}

export const TopBar: React.FC<TopBarProps> = ({
  user,
  projects,
  activeProject,
  activePage,
  runtimeConfig,
  byokStatus,
  shellLayout,
  shellTheme,
  focusMode,
  onSelectProject,
  onSelectPage,
  onCreateQuickProject,
  onOpenImportHtml,
  onOpenSfsGenerator,
  onOpenElements,
  onOpenPromptModal,
  onOpenByokModal,
  onSelectArchetype,
  onSelectShellTheme,
  onToggleFocusMode,
  onLogout,
}) => {
  const [menuOpen, setMenuOpen] = useState(false)
  const [labOpen, setLabOpen] = useState(false)
  const menuRef = useRef<HTMLDivElement | null>(null)
  const labRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    const close = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setMenuOpen(false)
      }
      if (labRef.current && !labRef.current.contains(e.target as Node)) {
        setLabOpen(false)
      }
    }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [])

  const isActiveBusy = Boolean(activePage?.is_running ?? activeProject?.is_running)
  const keyConfigured = Boolean(byokStatus?.configured)
  const lockedModel = byokStatus?.locked_model || runtimeConfig?.locked_model || 'claude-sonnet-4-6'
  const currentArch = getShellArchetypeMeta(shellLayout)
  const isSlim = shellLayout === 'split-v0'
  const isFloating = shellLayout === 'floating-figma'
  const isConsole = shellLayout === 'clinical-console'

  const pillRadius = isFloating ? '9999px' : isConsole ? '2px' : 'var(--pf-radius-sm)'

  return (
    <header
      className={`pf-panel shrink-0 border-b px-3.5 flex items-center justify-between gap-3 select-none z-30 ${
        isSlim ? 'h-[44px]' : isConsole ? 'h-[46px]' : 'h-[50px]'
      }`}
      style={{ borderColor: 'var(--pf-border)' }}
    >
      {/* Left: Brand + File Menu + Project Switcher */}
      <div className="flex items-center gap-2.5 min-w-0">
        <div className="flex items-center gap-2 shrink-0">
          <div
            className={`${isSlim ? 'w-7 h-7' : 'w-8 h-8'} flex items-center justify-center`}
            style={{
              backgroundColor: 'var(--pf-primary-bg)',
              color: 'var(--pf-primary-text)',
              borderRadius: isFloating ? '9999px' : isConsole ? '2px' : 'var(--pf-radius-sm)',
            }}
          >
            <Sparkles className="w-3.5 h-3.5" />
          </div>
          <div className="hidden sm:block leading-tight">
            <div className="text-[13px] font-semibold tracking-tight" style={{ color: 'var(--pf-text)' }}>
              ProtoForge
            </div>
            {!isSlim && (
              <div className="text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>
                {isConsole ? 'CLINICAL PROTOTYPE CONSOLE' : '临床/工业级原型工作台'}
              </div>
            )}
          </div>
        </div>

        {/* File / Workspace Dropdown Menu */}
        <div className="relative" ref={menuRef}>
          <button
            type="button"
            onClick={() => setMenuOpen((o) => !o)}
            className="pf-btn h-7 px-2 flex items-center gap-1 text-xs cursor-pointer whitespace-nowrap"
            style={{ borderRadius: pillRadius }}
          >
            <Menu className="w-3.5 h-3.5" />
            <ChevronDown className="w-3 h-3 opacity-70" />
          </button>

          {menuOpen && (
            <div className="pf-popover absolute left-0 top-9 w-52 p-1.5 z-50 space-y-0.5">
              <div className="px-2.5 py-1 text-[10px] font-medium" style={{ color: 'var(--pf-text-muted)' }}>
                项目与文件
              </div>
              <button
                onClick={() => {
                  setMenuOpen(false)
                  onCreateQuickProject()
                }}
                className="pf-btn-ghost w-full px-2.5 py-2 text-left text-xs flex items-center gap-2.5 cursor-pointer"
                style={{ color: 'var(--pf-text)' }}
              >
                <FolderPlus className="w-3.5 h-3.5" style={{ color: 'var(--pf-accent)' }} />
                新建原型项目
              </button>
              <button
                disabled={!activeProject || isActiveBusy}
                onClick={() => {
                  setMenuOpen(false)
                  onOpenImportHtml()
                }}
                className="pf-btn-ghost w-full px-2.5 py-2 text-left text-xs disabled:opacity-40 flex items-center gap-2.5 cursor-pointer"
                style={{ color: 'var(--pf-text)' }}
              >
                <FileUp className="w-3.5 h-3.5" style={{ color: 'var(--pf-info-text)' }} />
                导入已有 HTML
              </button>
              <button
                disabled={!activeProject || isActiveBusy}
                onClick={() => {
                  setMenuOpen(false)
                  onOpenSfsGenerator()
                }}
                className="pf-btn-ghost w-full px-2.5 py-2 text-left text-xs flex items-center gap-2.5 disabled:opacity-40 cursor-pointer"
                style={{ color: 'var(--pf-text)' }}
              >
                <FileText className="w-3.5 h-3.5" style={{ color: 'var(--pf-accent)' }} />
                生成 SFS 文档
              </button>
              <div className="my-1 border-t" style={{ borderColor: 'var(--pf-divider)' }} />
              <div className="px-2.5 py-1 text-[10px] font-medium" style={{ color: 'var(--pf-text-muted)' }}>
                团队资产与配置
              </div>
              <button
                onClick={() => {
                  setMenuOpen(false)
                  onOpenElements()
                }}
                className="pf-btn-ghost w-full px-2.5 py-2 text-left text-xs flex items-center gap-2.5 cursor-pointer"
                style={{ color: 'var(--pf-text)' }}
              >
                <Blocks className="w-3.5 h-3.5" style={{ color: 'var(--pf-accent)' }} />
                共享图元资源库
              </button>
              <button
                onClick={() => {
                  setMenuOpen(false)
                  onOpenPromptModal()
                }}
                className="pf-btn-ghost w-full px-2.5 py-2 text-left text-xs flex items-center gap-2.5 cursor-pointer"
                style={{ color: 'var(--pf-text)' }}
              >
                <FileText className="w-3.5 h-3.5" style={{ color: 'var(--pf-accent)' }} />
                提示词配置
              </button>
              <button
                onClick={() => {
                  setMenuOpen(false)
                  onOpenByokModal()
                }}
                className="pf-btn-ghost w-full px-2.5 py-2 text-left text-xs flex items-center gap-2.5 cursor-pointer"
                style={{ color: 'var(--pf-text)' }}
              >
                <KeyRound className="w-3.5 h-3.5" style={{ color: 'var(--pf-info-text)' }} />
                个人 API 密钥（BYOK）
              </button>
            </div>
          )}
        </div>

        <span className="h-4 w-px hidden md:block" style={{ backgroundColor: 'var(--pf-border)' }} />

        {/* Active Project / Page Breadcrumb Selector */}
        {projects.length > 0 && activeProject ? (
          <div className="flex items-center gap-1.5 min-w-0">
            <div
              className="pf-btn flex items-center gap-1.5 px-2.5 h-7 min-w-0 max-w-[180px]"
              style={{ borderRadius: pillRadius }}
            >
              <span
                className={`w-2 h-2 rounded-full shrink-0 ${isActiveBusy ? 'animate-ping' : ''}`}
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
            {activeProject.pages && activeProject.pages.length > 0 && activePage && onSelectPage && (
              <>
                <span className="text-xs select-none opacity-45" style={{ color: 'var(--pf-text-muted)' }}>
                  /
                </span>
                <div
                  className={`flex items-center gap-1.5 px-2.5 h-7 min-w-0 max-w-[200px] ${
                    activePage.page_type === 'flow' ? 'pf-btn-accent-soft' : 'pf-btn'
                  }`}
                  style={{ borderRadius: pillRadius }}
                >
                  <select
                    value={activePage.id}
                    onChange={(e) => onSelectPage(e.target.value)}
                    aria-label="切换页面"
                    className="bg-transparent text-xs font-medium focus:outline-none truncate cursor-pointer pr-1 min-w-0"
                    style={{ color: activePage.page_type === 'flow' ? 'var(--pf-accent-text)' : 'var(--pf-text)' }}
                  >
                    {activeProject.pages
                      .filter((pg) => pg.page_type === 'screen')
                      .map((pg) => (
                        <option key={pg.id} value={pg.id}>
                          {pg.name} {pg.current_version > 0 ? `(V${pg.current_version})` : '(草稿)'}
                        </option>
                      ))}
                    {activeProject.pages
                      .filter((pg) => pg.page_type === 'flow')
                      .map((pg) => (
                        <option key={pg.id} value={pg.id}>
                          🔗 {pg.name} {pg.current_version > 0 ? `(V${pg.current_version})` : '(未装配)'}
                        </option>
                      ))}
                  </select>
                </div>
              </>
            )}
          </div>
        ) : (
          <button
            onClick={onCreateQuickProject}
            className="pf-btn-accent-soft h-7 px-3 text-xs font-medium flex items-center gap-1.5 whitespace-nowrap cursor-pointer"
            style={{ borderRadius: pillRadius }}
          >
            <FolderPlus className="w-3.5 h-3.5" />
            新建项目
          </button>
        )}
      </div>

      {/* Right: Actions + 4-Archetype Shell Lab + Focus Mode + User */}
      <div className="flex items-center gap-1.5 shrink-0">
        <button
          type="button"
          disabled={!activeProject || isActiveBusy}
          onClick={onOpenSfsGenerator}
          title="根据版本产物和可选会话上下文生成 SFS 草稿"
          className="pf-btn hidden lg:inline-flex h-7 px-2.5 disabled:opacity-40 text-xs items-center gap-1.5 whitespace-nowrap cursor-pointer"
          style={{ borderRadius: pillRadius }}
        >
          <FileText className="w-3.5 h-3.5" style={{ color: 'var(--pf-accent)' }} />
          生成 SFS
        </button>

        <button
          type="button"
          disabled={!activeProject || isActiveBusy}
          onClick={onOpenImportHtml}
          title="将已有单文件 HTML 导入当前项目"
          className="pf-btn hidden lg:inline-flex h-7 px-2.5 disabled:opacity-40 text-xs items-center gap-1.5 whitespace-nowrap cursor-pointer"
          style={{ borderRadius: pillRadius }}
        >
          <FileUp className="w-3.5 h-3.5" style={{ color: 'var(--pf-accent)' }} />
          导入 HTML
        </button>

        <button
          type="button"
          onClick={onOpenElements}
          className="pf-btn hidden md:inline-flex h-7 px-2.5 text-xs items-center gap-1.5 whitespace-nowrap cursor-pointer"
          style={{ borderRadius: pillRadius }}
        >
          <Blocks className="w-3.5 h-3.5" style={{ color: 'var(--pf-accent)' }} />
          图元库
        </button>

        <button
          type="button"
          onClick={onOpenPromptModal}
          title="独立配置 Demo 生成规则、V0 一键还原与拆图元提示词"
          className="pf-btn hidden md:inline-flex h-7 px-2.5 text-xs items-center gap-1.5 whitespace-nowrap cursor-pointer"
          style={{ borderRadius: pillRadius }}
        >
          <FileText className="w-3.5 h-3.5" style={{ color: 'var(--pf-accent)' }} />
          提示词
        </button>

        <div
          title={`平台锁定主力模型：${lockedModel}`}
          className="hidden 2xl:inline-flex h-7 px-2 border text-[11px] items-center gap-1.5 whitespace-nowrap"
          style={{
            backgroundColor: 'var(--pf-bg-subtle)',
            borderColor: 'var(--pf-border)',
            color: 'var(--pf-text-secondary)',
            borderRadius: pillRadius,
          }}
        >
          <Lock className="w-3 h-3 shrink-0" style={{ color: 'var(--pf-accent)' }} />
          <span className="font-mono max-w-[120px] truncate">{lockedModel}</span>
        </div>

        <button
          type="button"
          onClick={onOpenByokModal}
          title="配置或更新您的个人 API Key"
          className={`h-7 px-2.5 text-xs flex items-center gap-1.5 whitespace-nowrap transition cursor-pointer ${
            keyConfigured ? 'pf-pill-success' : 'pf-pill-warn animate-pulse'
          }`}
          style={{ borderRadius: pillRadius }}
        >
          <KeyRound className="w-3.5 h-3.5 shrink-0" />
          <span className="font-mono text-[11px]">
            {keyConfigured ? byokStatus?.masked_key || '已配置' : '配置 Key'}
          </span>
        </button>

        {/* M3 4-Archetype Structural Layout + Color Lab Switcher */}
        <div className="relative" ref={labRef}>
          <button
            type="button"
            onClick={() => setLabOpen((o) => !o)}
            title="切换整套工作台交互架构与视觉风格（4 套不同布局与组件组合方案）"
            className="pf-btn-accent-soft h-7 px-2.5 flex items-center gap-1.5 text-[11px] font-medium whitespace-nowrap cursor-pointer"
            style={{ borderRadius: pillRadius }}
          >
            <LayoutTemplate className="w-3.5 h-3.5 shrink-0" />
            <span>{currentArch.shortName}</span>
            <ChevronDown className="w-3 h-3 opacity-70" />
          </button>

          {labOpen && (
            <div className="pf-popover absolute right-0 top-9 w-[370px] p-2.5 z-50 space-y-2.5">
              <div className="px-1 flex items-center justify-between">
                <div>
                  <div className="text-xs font-semibold" style={{ color: 'var(--pf-text)' }}>
                    工作台整体界面方案实验（4 套完整架构）
                  </div>
                  <div className="text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>
                    切换布局结构、组件形状、Trace 形态与版本导航组合
                  </div>
                </div>
              </div>

              <div className="space-y-1.5">
                {SHELL_ARCHETYPES.map((arch) => {
                  const active = arch.id === shellLayout
                  return (
                    <button
                      key={arch.id}
                      type="button"
                      onClick={() => {
                        onSelectArchetype(arch.id)
                        setLabOpen(false)
                      }}
                      className={`w-full text-left p-2.5 rounded-lg border transition cursor-pointer space-y-1 ${
                        active ? 'pf-btn-accent-soft' : 'pf-card-interactive'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-semibold" style={{ color: 'var(--pf-text)' }}>
                          {arch.name}
                        </span>
                        {active && <Check className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--pf-accent)' }} />}
                      </div>
                      <div className="flex items-center gap-1.5 text-[10px]">
                        <span className="font-mono" style={{ color: 'var(--pf-accent-text)' }}>
                          {arch.reference}
                        </span>
                        <span style={{ color: 'var(--pf-text-muted)' }}>·</span>
                        <span style={{ color: 'var(--pf-text-muted)' }}>{arch.layoutBadge}</span>
                      </div>
                      <p className="text-[10px] leading-snug" style={{ color: 'var(--pf-text-secondary)' }}>
                        {arch.description}
                      </p>
                    </button>
                  )
                })}
              </div>

              {/* Independent Color Palette Override Strip */}
              <div className="pt-2 border-t space-y-1.5" style={{ borderColor: 'var(--pf-divider)' }}>
                <div className="px-1 text-[10px] font-medium" style={{ color: 'var(--pf-text-muted)' }}>
                  可选：在当前架构下单独微调配色
                </div>
                <div className="grid grid-cols-5 gap-1">
                  {SHELL_THEMES.map((t) => {
                    const active = t.id === shellTheme
                    return (
                      <button
                        key={t.id}
                        type="button"
                        onClick={() => onSelectShellTheme(t.id)}
                        title={`${t.name}（${t.reference}）`}
                        className={`p-1.5 rounded border text-center cursor-pointer transition ${
                          active ? 'pf-btn-accent-soft font-semibold' : 'pf-card-interactive'
                        }`}
                      >
                        <div className="w-full h-3 rounded-sm overflow-hidden flex border border-black/15 mb-1">
                          <span className="flex-1" style={{ backgroundColor: t.swatches[1] }} />
                          <span className="w-2.5" style={{ backgroundColor: t.swatches[3] }} />
                        </div>
                        <div className="text-[9px] truncate" style={{ color: 'var(--pf-text)' }}>
                          {t.shortName.split(' ')[0]}
                        </div>
                      </button>
                    )
                  })}
                </div>
              </div>
            </div>
          )}
        </div>

        <button
          type="button"
          onClick={onToggleFocusMode}
          title={focusMode ? '恢复 AI 助手侧栏' : '专注画布'}
          className={`h-7 px-2 text-xs flex items-center gap-1 whitespace-nowrap cursor-pointer ${
            focusMode ? 'pf-btn-accent-soft' : 'pf-btn'
          }`}
          style={{ borderRadius: pillRadius }}
        >
          {focusMode ? <PanelRightOpen className="w-3.5 h-3.5" /> : <PanelRightClose className="w-3.5 h-3.5" />}
        </button>

        <span className="h-4 w-px" style={{ backgroundColor: 'var(--pf-border)' }} />

        <div className="flex items-center gap-1">
          <div
            title={`${user.display_name} (LDAP: ${user.ldap_username})`}
            className="pf-btn-accent-soft w-7 h-7 text-[11px] font-semibold flex items-center justify-center uppercase shrink-0"
            style={{ borderRadius: pillRadius }}
          >
            {user.ldap_username.slice(0, 2)}
          </div>
          <button
            type="button"
            onClick={onLogout}
            title={`退出登录 (${user.ldap_username})`}
            className="pf-btn-ghost p-1.5 cursor-pointer"
          >
            <LogOut className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>
    </header>
  )
}
