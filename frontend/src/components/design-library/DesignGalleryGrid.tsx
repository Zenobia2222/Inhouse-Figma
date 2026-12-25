import React, { useState } from 'react'
import { Check, Eye, Images, Loader2, Upload } from 'lucide-react'
import type { DesignAsset } from '../../types'
import { formatDate, versionLabelStyle } from './types'

interface DesignGalleryGridProps {
  mode: 'manage' | 'pick' | 'deconstruct_pick'
  assets: DesignAsset[]
  loading: boolean
  query: string
  hasSelectedProject: boolean
  activeAssetId: string | null
  drawerOpen: boolean
  /** Ordered asset IDs currently staged for multi-pick (in pick mode) */
  stagedAssetIds: string[]
  /** Already attached hashes in the current chat composer */
  existingHashes: Set<string>
  maxSelectable: number
  onInspectAsset: (asset: DesignAsset) => void
  onToggleStageAsset: (asset: DesignAsset) => void
  onDropUploadFile: (file: File) => void
  onTriggerUpload: () => void
}

export const DesignGalleryGrid: React.FC<DesignGalleryGridProps> = ({
  mode,
  assets,
  loading,
  query,
  hasSelectedProject,
  activeAssetId,
  drawerOpen,
  stagedAssetIds,
  existingHashes,
  maxSelectable,
  onInspectAsset,
  onToggleStageAsset,
  onDropUploadFile,
  onTriggerUpload,
}) => {
  const [dragOver, setDragOver] = useState(false)
  const isMultiPick = mode === 'pick'

  const handleDragOver = (e: React.DragEvent) => {
    if (!hasSelectedProject) return
    if (e.dataTransfer.types.includes('Files')) {
      e.preventDefault()
      setDragOver(true)
    }
  }

  const handleDragLeave = (e: React.DragEvent) => {
    if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
      setDragOver(false)
    }
  }

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault()
    setDragOver(false)
    if (!hasSelectedProject) return
    const f = e.dataTransfer.files?.[0]
    if (f && f.type.startsWith('image/')) {
      onDropUploadFile(f)
    }
  }

  return (
    <section
      onDragOver={handleDragOver}
      onDragLeave={handleDragLeave}
      onDrop={handleDrop}
      className="relative overflow-y-auto p-4 min-h-0 flex-1"
    >
      {/* Drag-to-upload overlay */}
      {dragOver && (
        <div
          className="absolute inset-3 z-20 rounded-2xl border-2 border-dashed flex flex-col items-center justify-center gap-2 backdrop-blur-xs pointer-events-none"
          style={{
            borderColor: 'var(--pf-accent)',
            backgroundColor: 'color-mix(in srgb, var(--pf-bg-panel) 84%, transparent)',
          }}
        >
          <div className="w-12 h-12 rounded-2xl pf-btn-accent-soft flex items-center justify-center">
            <Upload className="w-6 h-6" />
          </div>
          <p className="text-sm font-semibold">松手上传至当前目录</p>
          <p className="text-xs" style={{ color: 'var(--pf-text-muted)' }}>
            支持 PNG / JPG / WebP，团队全员立即可见并自动管理 v1 / v2 版本
          </p>
        </div>
      )}

      {loading ? (
        <div
          className="h-full flex items-center justify-center gap-2 text-xs"
          style={{ color: 'var(--pf-text-muted)' }}
        >
          <Loader2 className="w-4 h-4 animate-spin" />
          加载设计稿中...
        </div>
      ) : assets.length === 0 ? (
        <div className="h-full flex items-center justify-center p-6">
          <div
            className="w-full max-w-md rounded-2xl border-2 border-dashed p-8 text-center space-y-3 transition"
            style={{
              borderColor: 'var(--pf-border-strong)',
              backgroundColor: 'var(--pf-bg-subtle)',
            }}
          >
            <div className="w-11 h-11 mx-auto rounded-xl pf-btn-accent-soft flex items-center justify-center">
              <Images className="w-5 h-5" />
            </div>
            <div className="space-y-1">
              <p className="text-sm font-medium">
                {query.trim() ? '未找到匹配的设计稿' : '当前目录还没有设计稿'}
              </p>
              <p className="text-xs leading-relaxed" style={{ color: 'var(--pf-text-muted)' }}>
                {query.trim()
                  ? '试试换个关键词，或切换右上角的筛选范围'
                  : hasSelectedProject
                    ? '直接将 PNG / JPG 设计稿拖到这里，或点击下方按钮上传；全团队共享，改版自动递增 v1 → v2。'
                    : '请先在左侧新建一个共享项目，再上传设计稿。'}
              </p>
            </div>
            {!query.trim() && hasSelectedProject && (
              <button
                type="button"
                onClick={onTriggerUpload}
                className="pf-btn-primary px-4 py-1.5 text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer"
              >
                <Upload className="w-3.5 h-3.5" /> 上传首张设计稿
              </button>
            )}
          </div>
        </div>
      ) : (
        <div
          className={`grid gap-3.5 ${
            drawerOpen
              ? 'grid-cols-2 xl:grid-cols-3'
              : 'grid-cols-2 md:grid-cols-3 xl:grid-cols-4'
          }`}
        >
          {assets.map((asset) => {
            const isInspected = asset.id === activeAssetId && drawerOpen
            const stageIndex = stagedAssetIds.indexOf(asset.id)
            const isStaged = stageIndex >= 0
            const latest = asset.latest_version
            const alreadyAttached =
              isMultiPick && Boolean(latest?.image_hash && existingHashes.has(latest.image_hash.toLowerCase()))
            const labelTone = versionLabelStyle(latest?.version_label)

            return (
              <div
                key={asset.id}
                onClick={() => {
                  if (isMultiPick) {
                    if (!alreadyAttached) onToggleStageAsset(asset)
                  } else {
                    onInspectAsset(asset)
                  }
                }}
                className="group rounded-xl border overflow-hidden cursor-pointer transition flex flex-col hover:-translate-y-0.5 hover:shadow-md"
                style={{
                  borderColor: isStaged || isInspected ? 'var(--pf-accent)' : 'var(--pf-border)',
                  backgroundColor: 'var(--pf-bg-card)',
                  boxShadow: isStaged
                    ? '0 0 0 2px color-mix(in srgb, var(--pf-accent) 28%, transparent)'
                    : isInspected
                      ? '0 0 0 1px var(--pf-accent)'
                      : undefined,
                }}
              >
                {/* Visual-first thumbnail */}
                <div className="aspect-[16/10] bg-black/20 relative flex items-center justify-center overflow-hidden">
                  {latest?.thumb_url || latest?.image_url ? (
                    <img
                      src={latest.thumb_url || latest.image_url}
                      alt={asset.name}
                      loading="lazy"
                      className="w-full h-full object-contain p-1.5 transition-transform duration-200 group-hover:scale-[1.02]"
                    />
                  ) : (
                    <Images className="w-7 h-7 opacity-25" />
                  )}

                  {/* Top-left: selection badge (pick mode) or status dot */}
                  {isMultiPick ? (
                    <div className="absolute top-2 left-2 flex items-center gap-1">
                      {alreadyAttached ? (
                        <span className="px-2 py-0.5 rounded-full text-[10px] font-medium bg-black/75 text-white/90 backdrop-blur-xs">
                          已在对话中
                        </span>
                      ) : isStaged ? (
                        <span
                          className="px-2 py-0.5 rounded-full text-[10px] font-semibold text-white inline-flex items-center gap-1 shadow"
                          style={{ backgroundColor: 'var(--pf-accent)' }}
                        >
                          <Check className="w-3 h-3" />
                          {maxSelectable > 1 ? `已选 #${stageIndex + 1}` : '已选'}
                        </span>
                      ) : (
                        <span className="w-5 h-5 rounded-full border border-white/60 bg-black/35 opacity-0 group-hover:opacity-100 transition flex items-center justify-center text-white text-[10px]">
                          +
                        </span>
                      )}
                    </div>
                  ) : null}

                  {/* Top-right: version pill */}
                  <span className="absolute top-2 right-2 px-1.5 py-0.5 rounded-md bg-black/70 text-white text-[10px] font-mono backdrop-blur-xs">
                    v{asset.latest_version_num}
                  </span>

                  {/* Bottom-right hover action: inspect detail/versions */}
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation()
                      onInspectAsset(asset)
                    }}
                    title="查看历史版本与详情"
                    className="absolute bottom-2 right-2 px-2 py-1 rounded-md bg-black/75 text-white text-[10px] inline-flex items-center gap-1 opacity-0 group-hover:opacity-100 transition hover:bg-black/90 cursor-pointer backdrop-blur-xs"
                  >
                    <Eye className="w-3 h-3" />
                    {isMultiPick ? '历史版本' : '详情'}
                  </button>
                </div>

                {/* Minimal metadata */}
                <div className="px-2.5 py-2 space-y-1">
                  <div className="flex items-center justify-between gap-1.5">
                    <span className="text-xs font-medium truncate" title={asset.name}>
                      {asset.name}
                    </span>
                    {labelTone && latest?.version_label && (
                      <span
                        className="px-1.5 py-0.5 rounded text-[9px] font-medium inline-flex items-center gap-1 shrink-0"
                        style={{ backgroundColor: labelTone.bg, color: labelTone.text }}
                      >
                        <span className="w-1.5 h-1.5 rounded-full" style={{ backgroundColor: labelTone.dot }} />
                        {latest.version_label}
                      </span>
                    )}
                  </div>
                  <div
                    className="text-[10px] flex items-center justify-between gap-1"
                    style={{ color: 'var(--pf-text-muted)' }}
                  >
                    <span className="truncate">
                      {asset.folder_name || '未分类'}
                      {asset.version_count > 1 ? ` · ${asset.version_count} 版` : ''}
                    </span>
                    <span className="shrink-0 font-mono">{formatDate(asset.updated_at)}</span>
                  </div>
                </div>
              </div>
            )
          })}
        </div>
      )}
    </section>
  )
}
