import React from 'react'
import {
  ArrowLeftRight,
  Check,
  Loader2,
  Pencil,
  Scissors,
  Trash2,
  Upload,
  X,
  ZoomIn,
} from 'lucide-react'
import type { DesignAssetDetail, DesignAssetVersion, DesignLibraryFolder } from '../../types'
import { formatDate, formatSize, versionLabelStyle } from './types'

interface DesignDetailDrawerProps {
  mode: 'manage' | 'pick' | 'deconstruct_pick'
  activeAssetId: string | null
  detail: DesignAssetDetail | null
  loading: boolean
  folders: DesignLibraryFolder[]
  selectedVersion: DesignAssetVersion | null
  selectedVersionId: string | null
  compareMode: boolean
  compareLeftId: string | null
  compareRightId: string | null
  canDeconstruct: boolean
  onCloseDrawer: () => void
  onSelectVersionId: (versionId: string) => void
  onToggleCompareMode: () => void
  onChangeCompareLeft: (id: string) => void
  onChangeCompareRight: (id: string) => void
  onZoomImage: (img: { url: string; title: string }) => void
  onRenameAsset: () => void
  onMoveAsset: (folderId: string) => void
  onDeleteAsset: () => void
  onOpenAppendVersion: () => void
  onDeleteVersion: (v: DesignAssetVersion) => void
  onPickThisVersion?: (detail: DesignAssetDetail, version: DesignAssetVersion) => void
  onDeconstructThisVersion?: (detail: DesignAssetDetail, version: DesignAssetVersion) => void
}

export const DesignDetailDrawer: React.FC<DesignDetailDrawerProps> = ({
  mode,
  activeAssetId,
  detail,
  loading,
  folders,
  selectedVersion,
  selectedVersionId,
  compareMode,
  compareLeftId,
  compareRightId,
  canDeconstruct,
  onCloseDrawer,
  onSelectVersionId,
  onToggleCompareMode,
  onChangeCompareLeft,
  onChangeCompareRight,
  onZoomImage,
  onRenameAsset,
  onMoveAsset,
  onDeleteAsset,
  onOpenAppendVersion,
  onDeleteVersion,
  onPickThisVersion,
  onDeconstructThisVersion,
}) => {
  // H6 guard: never render or mutate mismatched detail
  const isAligned = Boolean(detail && activeAssetId && detail.id === activeAssetId)
  const compareLeft = detail?.versions.find((v) => v.id === compareLeftId) || null
  const compareRight = detail?.versions.find((v) => v.id === compareRightId) || null

  return (
    <aside
      className="border-l flex flex-col min-h-0 w-[360px] shrink-0"
      style={{ borderColor: 'var(--pf-border)', backgroundColor: 'var(--pf-bg-panel)' }}
    >
      {loading || !isAligned ? (
        <div
          className="h-full flex flex-col items-center justify-center text-xs gap-2"
          style={{ color: 'var(--pf-text-muted)' }}
        >
          <Loader2 className="w-4 h-4 animate-spin" />
          加载设计稿详情...
        </div>
      ) : detail ? (
        <>
          {/* Drawer header */}
          <div className="p-3.5 border-b space-y-2.5 shrink-0" style={{ borderColor: 'var(--pf-divider)' }}>
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0">
                <h3 className="text-sm font-semibold truncate" title={detail.name}>
                  {detail.name}
                </h3>
                <p className="text-[11px] mt-0.5 flex items-center gap-2" style={{ color: 'var(--pf-text-muted)' }}>
                  <span>{detail.creator_ldap}</span>
                  <span>{detail.version_count} 个版本</span>
                </p>
              </div>
              <div className="flex items-center gap-0.5 shrink-0">
                <button
                  type="button"
                  onClick={onRenameAsset}
                  title="重命名设计稿"
                  className="pf-btn-ghost p-1.5 cursor-pointer"
                >
                  <Pencil className="w-3.5 h-3.5" />
                </button>
                <button
                  type="button"
                  onClick={onDeleteAsset}
                  title="删除设计稿"
                  className="pf-btn-ghost p-1.5 text-red-400 cursor-pointer"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                </button>
                <button
                  type="button"
                  onClick={onCloseDrawer}
                  title="关闭详情"
                  className="pf-btn-ghost p-1.5 cursor-pointer"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              </div>
            </div>
          </div>

          {/* Drawer scrollable content */}
          <div className="flex-1 overflow-y-auto p-3.5 space-y-3.5 text-xs">
            {/* Preview or side-by-side compare */}
            {compareMode && detail.versions.length >= 2 ? (
              <div className="space-y-2">
                <div className="grid grid-cols-2 gap-2">
                  <select
                    value={compareLeftId || ''}
                    onChange={(e) => onChangeCompareLeft(e.target.value)}
                    className="pf-input px-1.5 py-1 text-[11px]"
                  >
                    {detail.versions.map((v) => (
                      <option key={v.id} value={v.id}>
                        v{v.version_num} {v.is_latest ? '(最新)' : ''}
                      </option>
                    ))}
                  </select>
                  <select
                    value={compareRightId || ''}
                    onChange={(e) => onChangeCompareRight(e.target.value)}
                    className="pf-input px-1.5 py-1 text-[11px]"
                  >
                    {detail.versions.map((v) => (
                      <option key={v.id} value={v.id}>
                        v{v.version_num} {v.is_latest ? '(最新)' : ''}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="grid grid-cols-2 gap-2">
                  {[compareLeft, compareRight].map((cv, i) => (
                    <div
                      key={i}
                      onClick={() =>
                        cv && onZoomImage({ url: cv.image_url, title: `${detail.name} v${cv.version_num}` })
                      }
                      className="rounded-lg border bg-black/20 h-36 flex items-center justify-center overflow-hidden cursor-zoom-in relative"
                      style={{ borderColor: 'var(--pf-border)' }}
                    >
                      {cv ? (
                        <>
                          <img src={cv.image_url} alt={`v${cv.version_num}`} className="max-w-full max-h-full object-contain" />
                          <span className="absolute bottom-1 left-1 px-1.5 py-0.5 rounded bg-black/70 text-white text-[9px] font-mono">
                            v{cv.version_num}
                          </span>
                        </>
                      ) : null}
                    </div>
                  ))}
                </div>
              </div>
            ) : selectedVersion ? (
              <div className="space-y-1.5">
                <div
                  onClick={() =>
                    onZoomImage({
                      url: selectedVersion.image_url,
                      title: `${detail.name} v${selectedVersion.version_num}`,
                    })
                  }
                  className="relative rounded-lg border bg-black/20 h-44 flex items-center justify-center overflow-hidden cursor-zoom-in group"
                  style={{ borderColor: 'var(--pf-border)' }}
                >
                  <img
                    src={selectedVersion.image_url}
                    alt={detail.name}
                    className="max-w-full max-h-full object-contain p-1"
                  />
                  <span className="absolute bottom-2 right-2 px-2 py-0.5 rounded-md bg-black/70 text-white text-[10px] inline-flex items-center gap-1 opacity-85 group-hover:opacity-100">
                    <ZoomIn className="w-3 h-3" /> 查看大图
                  </span>
                </div>
                <div
                  className="flex items-center justify-between text-[10px] font-mono"
                  style={{ color: 'var(--pf-text-muted)' }}
                >
                  <span>
                    {selectedVersion.width}×{selectedVersion.height} ({formatSize(selectedVersion.file_size)})
                  </span>
                  <span>
                    {selectedVersion.uploader_ldap} {formatDate(selectedVersion.created_at)}
                  </span>
                </div>
              </div>
            ) : null}

            {/* Primary version actions */}
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={onOpenAppendVersion}
                className="pf-btn flex-1 py-1.5 text-[11px] font-medium inline-flex items-center justify-center gap-1 cursor-pointer"
              >
                <Upload className="w-3 h-3" /> 上传新版 (v{detail.latest_version_num + 1})
              </button>
              <button
                type="button"
                disabled={detail.versions.length < 2}
                onClick={onToggleCompareMode}
                className={`pf-btn px-2.5 py-1.5 text-[11px] inline-flex items-center gap-1 cursor-pointer disabled:opacity-40 ${
                  compareMode ? 'pf-btn-accent-soft' : ''
                }`}
              >
                <ArrowLeftRight className="w-3 h-3" /> 对比
              </button>
            </div>

            {/* Version timeline */}
            <div className="space-y-1.5">
              <div
                className="text-[11px] font-medium"
                style={{ color: 'var(--pf-text-secondary)' }}
              >
                历史版本
              </div>
              <div className="space-y-1.5">
                {detail.versions.map((v) => {
                  const isSel = v.id === selectedVersionId
                  const tone = versionLabelStyle(v.version_label)
                  return (
                    <div
                      key={v.id}
                      onClick={() => onSelectVersionId(v.id)}
                      className="p-2.5 rounded-lg border cursor-pointer transition space-y-1"
                      style={{
                        borderColor: isSel ? 'var(--pf-accent)' : 'var(--pf-border)',
                        backgroundColor: isSel ? 'var(--pf-bg-card)' : 'var(--pf-bg-subtle)',
                      }}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5 min-w-0">
                          <span className="font-mono font-semibold text-xs">v{v.version_num}</span>
                          {v.is_latest && (
                            <span className="pf-btn-accent-soft px-1.5 py-0.2 rounded text-[9px] font-medium">
                              最新
                            </span>
                          )}
                          {tone && v.version_label && (
                            <span
                              className="px-1.5 py-0.2 rounded text-[9px] font-medium"
                              style={{ backgroundColor: tone.bg, color: tone.text }}
                            >
                              {v.version_label}
                            </span>
                          )}
                        </div>
                        <div className="flex items-center gap-1 shrink-0">
                          <span className="text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>
                            {formatDate(v.created_at)}
                          </span>
                          {detail.versions.length > 1 && (
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation()
                                onDeleteVersion(v)
                              }}
                              title={`删除 v${v.version_num}`}
                              className="p-0.5 rounded hover:bg-red-500/15 text-red-400 cursor-pointer"
                            >
                              <Trash2 className="w-3 h-3" />
                            </button>
                          )}
                        </div>
                      </div>
                      {v.note && (
                        <p className="text-[11px] leading-snug" style={{ color: 'var(--pf-text-secondary)' }}>
                          {v.note}
                        </p>
                      )}
                      <div className="text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>
                        上传人：{v.uploader_ldap}
                      </div>
                    </div>
                  )
                })}
              </div>
            </div>

            {/* Collapsed secondary setting: move folder */}
            <details
              className="rounded-lg border px-2.5 py-2 text-[11px]"
              style={{ borderColor: 'var(--pf-divider)', backgroundColor: 'var(--pf-bg-subtle)' }}
            >
              <summary
                className="cursor-pointer select-none font-medium"
                style={{ color: 'var(--pf-text-secondary)' }}
              >
                移动文件夹
              </summary>
              <div className="mt-2">
                <select
                  value={detail.folder_id || 'uncategorized'}
                  onChange={(e) => onMoveAsset(e.target.value)}
                  className="pf-input w-full px-2 py-1 text-xs cursor-pointer"
                >
                  <option value="uncategorized">未分类</option>
                  {folders.map((f) => (
                    <option key={f.id} value={f.id}>
                      {f.name}
                    </option>
                  ))}
                </select>
              </div>
            </details>
          </div>

          {/* Drawer footer CTA */}
          {selectedVersion && (
            <div
              className="p-3 border-t flex items-center gap-2 shrink-0"
              style={{ borderColor: 'var(--pf-divider)', backgroundColor: 'var(--pf-bg-subtle)' }}
            >
              {mode === 'deconstruct_pick' && onPickThisVersion ? (
                <button
                  type="button"
                  onClick={() => onPickThisVersion(detail, selectedVersion)}
                  className="pf-btn-primary flex-1 py-2 text-xs font-medium inline-flex items-center justify-center gap-1.5 cursor-pointer"
                >
                  <Scissors className="w-3.5 h-3.5" />
                  拆解 v{selectedVersion.version_num}
                </button>
              ) : (
                <>
                  {onPickThisVersion && (
                    <button
                      type="button"
                      onClick={() => onPickThisVersion(detail, selectedVersion)}
                      className="pf-btn-primary flex-1 py-2 text-xs font-medium inline-flex items-center justify-center gap-1.5 cursor-pointer"
                    >
                      <Check className="w-3.5 h-3.5" />
                      {mode === 'pick'
                        ? `选择 v${selectedVersion.version_num}`
                        : `使用 v${selectedVersion.version_num}`}
                    </button>
                  )}
                  {onDeconstructThisVersion && (
                    <button
                      type="button"
                      disabled={!canDeconstruct}
                      title={
                        canDeconstruct
                          ? '直接以此版本进入拆图元'
                          : '当前页面为联调页或已绑定 MasterGo 快照，暂不支持拆图元'
                      }
                      onClick={() => onDeconstructThisVersion(detail, selectedVersion)}
                      className="pf-btn px-3 py-2 text-xs inline-flex items-center gap-1 cursor-pointer disabled:opacity-40"
                    >
                      <Scissors className="w-3.5 h-3.5" /> 拆图元
                    </button>
                  )}
                </>
              )}
            </div>
          )}
        </>
      ) : null}
    </aside>
  )
}
