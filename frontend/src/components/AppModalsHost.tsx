import { Loader2, X } from 'lucide-react'
import { ApiKeyModal } from './ApiKeyModal'
import { DesignDeconstructModal } from './DesignDeconstructModal'
import { DesignLibraryModal } from './DesignLibraryModal'
import { ElementLibraryModal } from './ElementLibraryModal'
import { ImportHtmlModal } from './ImportHtmlModal'
import { MasterGoImportModal } from './MasterGoImportModal'
import { SfsGeneratorModal } from './SfsGeneratorModal'
import { HtmlStudioHost } from './HtmlStudioHost'
import { PromptConfigModal } from './PromptConfigModal'
import type { useAppModals } from '../hooks/useAppModals'
import type { useReferenceDesigns } from '../hooks/useReferenceDesigns'
import type { ToastItem, useToast } from '../hooks/useToast'
import type { useWorkspaceMode } from '../hooks/useWorkspaceMode'
import type {
  ImportHtmlOut, PageControlItem, Project, ProjectPage, ProjectVersion, SharedElement, UserApiKeyStatus,
} from '../types'

interface AppModalsHostProps {
  modals: ReturnType<typeof useAppModals>
  workspace: ReturnType<typeof useWorkspaceMode>
  designs: ReturnType<typeof useReferenceDesigns>
  toasts: ToastItem[]
  toast: ReturnType<typeof useToast>['pushToast']
  activeProject: Project | null
  activeProjectId: string | null
  activePage: ProjectPage | null
  effectivePageId: string | null
  attachedElements: SharedElement[]
  sharedElements: SharedElement[]
  refreshSharedElements: () => Promise<void>
  setPromptDraft: (value: string) => void
  byokStatus: UserApiKeyStatus | null
  setByokStatus: (next: UserApiKeyStatus) => void
  versions: ProjectVersion[]
  selectedVersion: number | null
  pageControls: PageControlItem[]
  previewHtml: string
  loadPageState: (projectId: string, pageId: string) => Promise<void>
  handleImportedHtml: (res: ImportHtmlOut) => Promise<void>
}

export function AppModalsHost({
  modals, workspace, designs, toasts, toast, activeProject, activeProjectId, activePage, effectivePageId,
  attachedElements, sharedElements, refreshSharedElements, setPromptDraft, byokStatus, setByokStatus,
  versions, selectedVersion, pageControls, previewHtml, loadPageState, handleImportedHtml,
}: AppModalsHostProps) {
  const {
    shortcutsModalOpen, setShortcutsModalOpen, elementModalMode, setElementModalMode,
    designLibraryOpen, designLibraryMode, designLibraryUploadFile, setDesignLibraryOpen,
    deconstructModalOpen, setDeconstructModalOpen, deconstructInitialRef, setDeconstructInitialRef,
    masterGoModalOpen, setMasterGoModalOpen, byokModalOpen, setByokModalOpen, byokFocusSection,
    sfsTargets, setSfsTargets, htmlStudioOpen, setHtmlStudioOpen, promptModalOpen, setPromptModalOpen,
    importModalOpen, setImportModalOpen,
  } = modals
  const {
    pendingModeSwitch, pendingPatchCount, savingModeSwitch, cancelModeSwitch, discardAndSwitch, saveAndSwitch,
  } = workspace
  const {
    updateSharedSelection, referenceDesigns, canAttachDesign, handlePickFromLibrary, handlePickMultipleFromLibrary,
    handleBringToChat, activeMasterGoBundle, recoverableMasterGoBundle, bindMasterGoBundle,
  } = designs

  return (
    <>
      {/* Unsaved visual-edit patches confirmation when leaving Edit mode */}
      {pendingModeSwitch && (
        <div className="fixed inset-0 z-50 bg-black/50 backdrop-blur-xs flex items-center justify-center p-4">
          <div
            className="pf-panel w-full max-w-sm rounded-xl border p-4 space-y-3 shadow-2xl"
            style={{ borderColor: 'var(--pf-border-strong)' }}
          >
            <h3 className="text-sm font-semibold" style={{ color: 'var(--pf-text)' }}>
              当前有 {pendingPatchCount} 项未保存的画布微调
            </h3>
            <p className="text-xs leading-relaxed" style={{ color: 'var(--pf-text-muted)' }}>
              切换模式前请选择将微调保存为新版本，或放弃当前未保存的拖拽修改。
            </p>
            <div className="flex items-center justify-end gap-2 pt-1">
              <button
                type="button"
                disabled={savingModeSwitch}
                onClick={cancelModeSwitch}
                className="pf-btn-ghost px-2.5 py-1.5 text-xs cursor-pointer disabled:opacity-40"
              >
                取消
              </button>
              <button
                type="button"
                disabled={savingModeSwitch}
                onClick={discardAndSwitch}
                className="pf-btn px-2.5 py-1.5 text-xs cursor-pointer disabled:opacity-40"
                style={{ color: 'var(--pf-danger-text)' }}
              >
                丢弃并切换
              </button>
              <button
                type="button"
                disabled={savingModeSwitch}
                onClick={saveAndSwitch}
                className="pf-btn-primary px-3 py-1.5 text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-40"
              >
                {savingModeSwitch && <Loader2 className="w-3 h-3 animate-spin" />}
                保存并切换
              </button>
            </div>
          </div>
        </div>
      )}

      {/* QoL-6: Global Shortcuts Cheatsheet Modal */}
      {shortcutsModalOpen && (
        <div
          className="fixed inset-0 z-50 bg-black/50 backdrop-blur-xs flex items-center justify-center p-4"
          onClick={() => setShortcutsModalOpen(false)}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="pf-panel w-full max-w-lg rounded-2xl border p-5 space-y-4 shadow-2xl"
            style={{ borderColor: 'var(--pf-border-strong)' }}
          >
            <div className="flex items-center justify-between gap-3">
              <div>
                <h3 className="text-sm font-semibold" style={{ color: 'var(--pf-text)' }}>
                  快捷键速查
                </h3>
                <p className="text-[11px] mt-0.5" style={{ color: 'var(--pf-text-muted)' }}>
                  输入框聚焦时自动跳过字母/数字快捷键，避免干扰打字
                </p>
              </div>
              <button
                type="button"
                onClick={() => setShortcutsModalOpen(false)}
                className="pf-btn-ghost w-7 h-7 flex items-center justify-center cursor-pointer"
                aria-label="关闭快捷键速查"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs">
              {[
                { key: 'Alt + 1', desc: '切换到「交互定义」模式' },
                { key: 'Alt + 2', desc: '切换到「控件编辑」模式' },
                { key: 'Alt + 3', desc: '切换到全屏「演示」模式' },
                { key: 'Alt + S', desc: '定义模式切换画布吸管点选' },
                { key: 'Ctrl / ⌘ + Z', desc: '编辑模式单步撤回微调' },
                { key: 'Shift + 1', desc: '画布缩放一键适应并居中' },
                { key: 'Space + 拖拽', desc: '抓手平移画布（中键亦可）' },
                { key: 'Ctrl / ⌘ + 滚轮', desc: '画布无极放大 / 缩小' },
                { key: '?', desc: '打开或关闭快捷键速查' },
                { key: 'Esc', desc: '取消吸管 / 退出演示 / 清选' },
              ].map((item) => (
                <div
                  key={item.key}
                  className="flex items-center justify-between gap-2 px-2.5 py-2 rounded-lg border"
                  style={{ borderColor: 'var(--pf-divider)', backgroundColor: 'var(--pf-bg-subtle)' }}
                >
                  <span className="truncate" style={{ color: 'var(--pf-text-secondary)' }}>
                    {item.desc}
                  </span>
                  <kbd
                    className="px-1.5 py-0.5 rounded border text-[10px] font-mono shrink-0"
                    style={{
                      borderColor: 'var(--pf-border-strong)',
                      backgroundColor: 'var(--pf-bg-panel)',
                      color: 'var(--pf-text)',
                    }}
                  >
                    {item.key}
                  </kbd>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* Modals */}
      <ElementLibraryModal
        open={elementModalMode !== null}
        mode={elementModalMode || 'manage'}
        initialSelectedIds={attachedElements.map((e) => e.id)}
        onClose={() => {
          setElementModalMode(null)
          refreshSharedElements()
        }}
        onConfirmPick={updateSharedSelection}
        onOpenDeconstruct={() => {
          setElementModalMode(null)
          setDeconstructModalOpen(true)
        }}
        onToast={toast}
      />

      <DesignLibraryModal
        open={designLibraryOpen}
        mode={designLibraryMode}
        currentWorkspaceProjectName={activeProject?.name}
        initialUploadFile={designLibraryUploadFile}
        existingHashes={referenceDesigns.map((rd) => rd.image_hash)}
        canDeconstruct={canAttachDesign}
        onClose={modals.closeDesignLibrary}
        onPickVersion={handlePickFromLibrary}
        onPickMultiple={handlePickMultipleFromLibrary}
        onDeconstructVersion={(picked) => {
          if (!canAttachDesign) {
            toast('当前页面不支持拆图元（联调页或已绑定 MasterGo 快照）', 'error')
            return
          }
          setDeconstructInitialRef({
            source_hash: picked.version.image_hash,
            image_url: picked.version.image_url,
            width: picked.version.width,
            height: picked.version.height,
            name: picked.asset.name,
            design_asset_id: picked.asset.id,
            design_version_id: picked.version.id,
            design_version_num: picked.version.version_num,
            version_label: picked.version.version_label,
          })
          setDesignLibraryOpen(false)
          setDeconstructModalOpen(true)
        }}
        onToast={toast}
      />

      <DesignDeconstructModal
        key={effectivePageId}
        open={deconstructModalOpen}
        projectId={activeProjectId}
        sharedElements={sharedElements}
        initialLibraryRef={deconstructInitialRef}
        onOpenDesignLibraryPick={modals.openDeconstructPicker}
        onClose={modals.closeDeconstruct}
        onBringToChat={handleBringToChat}
        onSharedElementsUpdated={refreshSharedElements}
        onOpenByokModal={() => setByokModalOpen(true)}
        onToast={toast}
      />

      <MasterGoImportModal
        open={masterGoModalOpen}
        projectId={activeProjectId}
        pageId={effectivePageId}
        masterGoTokenConfigured={Boolean(byokStatus?.mastergo_token_configured)}
        initialBundle={activeMasterGoBundle || recoverableMasterGoBundle}
        onClose={() => setMasterGoModalOpen(false)}
        onOpenSettings={modals.openMasterGoSettings}
        onApplyBundleToChat={(bundle) => {
          if (!bindMasterGoBundle(bundle)) return
          if (bundle.prefill_prompt) {
            setPromptDraft(bundle.prefill_prompt)
          }
          toast(`已将 MasterGo 快照「${bundle.frame_name || bundle.layer_id}」填入对话，请确认或补充业务说明后发送`, 'success')
        }}
        onToast={toast}
      />

      <ApiKeyModal
        open={byokModalOpen}
        status={byokStatus}
        focusSection={byokFocusSection}
        onClose={modals.closeByok}
        onUpdated={(next) => setByokStatus(next)}
      />

      {sfsTargets && activeProject && (
        <SfsGeneratorModal
          project={activeProject}
          activePage={activePage}
          versions={versions}
          selectedVersion={selectedVersion}
          initialTargets={sfsTargets}
          pageControls={pageControls}
          defaultSkill={byokStatus?.harness?.sfs_skill}
          previewHtml={previewHtml}
          onClose={() => setSfsTargets(null)}
        />
      )}

      {htmlStudioOpen && activeProjectId && activePage && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-6">
          <div className="relative flex h-[85vh] w-[92vw] flex-col rounded-lg bg-white text-gray-900 shadow-xl">
            <div className="flex items-center justify-between border-b px-4 py-2 text-sm">
              <span>HTML 原型工作台 · {activePage.name}</span>
              <button className="rounded px-2 py-1" onClick={() => setHtmlStudioOpen(false)}>关闭</button>
            </div>
            <div className="min-h-0 flex-1">
              <HtmlStudioHost
                pageId={activePage.id}
                pageSession={designs.pageSession}
                onImported={() => void loadPageState(activeProjectId, activePage.id)}
              />
            </div>
          </div>
        </div>
      )}

      <PromptConfigModal
        open={promptModalOpen}
        status={byokStatus}
        onClose={() => setPromptModalOpen(false)}
        onUpdated={(next) => setByokStatus(next)}
        onOpenByokModal={() => setByokModalOpen(true)}
        onToast={toast}
      />

      <ImportHtmlModal
        open={importModalOpen}
        project={activeProject}
        activePage={activePage}
        onClose={() => setImportModalOpen(false)}
        onImported={handleImportedHtml}
      />

      {/* Toast Stack */}
      <div className="fixed bottom-5 right-5 z-[60] flex flex-col gap-2 pointer-events-none">
        {toasts.map((t) => (
          <div
            key={t.id}
            className={`px-4 py-2.5 rounded-lg text-xs shadow-lg pointer-events-auto ${
              t.tone === 'success'
                ? 'pf-pill-success'
                : t.tone === 'error'
                  ? 'pf-pill-danger'
                  : 'pf-popover'
            }`}
          >
            {t.message}
          </div>
        ))}
      </div>
    </>
  )
}
