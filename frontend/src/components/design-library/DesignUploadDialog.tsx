import React, { useRef } from 'react'
import { AlertTriangle, Loader2, Upload, X } from 'lucide-react'
import type { DuplicatePrompt } from './types'
import { VERSION_LABELS } from './types'

interface DesignUploadDialogProps {
  mode: 'create' | 'append'
  assetNameForAppend?: string
  nextVersionNum?: number
  uploadFile: File | null
  uploadName: string
  uploadLabel: string
  uploadNote: string
  uploadMasterGoUrl: string
  uploading: boolean
  duplicateInfo: DuplicatePrompt | null
  onChangeFile: (file: File | null) => void
  onChangeName: (name: string) => void
  onChangeLabel: (label: string) => void
  onChangeNote: (note: string) => void
  onChangeMasterGoUrl: (url: string) => void
  onCancel: () => void
  onSubmit: (force?: boolean) => void
  onJumpExistingDuplicate: (dup: DuplicatePrompt) => void
}

export const DesignUploadDialog: React.FC<DesignUploadDialogProps> = ({
  mode,
  assetNameForAppend,
  nextVersionNum,
  uploadFile,
  uploadName,
  uploadLabel,
  uploadNote,
  uploadMasterGoUrl,
  uploading,
  duplicateInfo,
  onChangeFile,
  onChangeName,
  onChangeLabel,
  onChangeNote,
  onChangeMasterGoUrl,
  onCancel,
  onSubmit,
  onJumpExistingDuplicate,
}) => {
  const inputRef = useRef<HTMLInputElement | null>(null)

  const handleSelectFile = (f: File | null) => {
    onChangeFile(f)
    if (f && mode === 'create' && !uploadName.trim()) {
      onChangeName(f.name.replace(/\.[^.]+$/, '').slice(0, 80))
    }
  }

  return (
    <div className="fixed inset-0 z-[60] bg-black/60 backdrop-blur-xs flex items-center justify-center p-4">
      <div
        className="w-full max-w-md rounded-2xl border p-5 space-y-4 shadow-2xl"
        style={{
          backgroundColor: 'var(--pf-bg-panel)',
          borderColor: 'var(--pf-border-strong)',
          color: 'var(--pf-text)',
        }}
      >
        <div className="flex items-center justify-between">
          <div>
            <h3 className="text-sm font-semibold">
              {mode === 'create'
                ? '上传新设计稿'
                : `上传新版 · ${assetNameForAppend} (v${nextVersionNum})`}
            </h3>
            <p className="text-[11px] mt-0.5" style={{ color: 'var(--pf-text-muted)' }}>
              支持 PNG / JPG / WebP（≤ 20MB），自动保存为不可变版本
            </p>
          </div>
          <button type="button" onClick={onCancel} className="pf-btn-ghost p-1 cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* File picker dropzone */}
        <input
          ref={inputRef}
          type="file"
          accept="image/png,image/jpeg,image/webp"
          className="hidden"
          onChange={(e) => handleSelectFile(e.target.files?.[0] ?? null)}
        />
        <div
          onClick={() => inputRef.current?.click()}
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => {
            e.preventDefault()
            const f = e.dataTransfer.files?.[0]
            if (f) handleSelectFile(f)
          }}
          className="rounded-xl border-2 border-dashed p-4 text-center cursor-pointer transition hover:border-[var(--pf-accent)]"
          style={{
            borderColor: uploadFile ? 'var(--pf-accent)' : 'var(--pf-border-strong)',
            backgroundColor: 'var(--pf-bg-subtle)',
          }}
        >
          {uploadFile ? (
            <div className="space-y-0.5">
              <p className="text-xs font-medium truncate">{uploadFile.name}</p>
              <p className="text-[10px]" style={{ color: 'var(--pf-text-muted)' }}>
                {(uploadFile.size / 1024).toFixed(1)} KB · 点击可更换图片
              </p>
            </div>
          ) : (
            <div className="space-y-1">
              <Upload className="w-5 h-5 mx-auto opacity-60" />
              <p className="text-xs">点击或拖入设计稿图片</p>
            </div>
          )}
        </div>

        {/* Form fields */}
        <div className="space-y-3 text-xs">
          {mode === 'create' && (
            <label className="block space-y-1">
              <span style={{ color: 'var(--pf-text-secondary)' }}>设计稿名称</span>
              <input
                type="text"
                value={uploadName}
                onChange={(e) => onChangeName(e.target.value)}
                placeholder="例如：患者检查主界面"
                maxLength={120}
                className="pf-input w-full px-2.5 py-1.5 text-xs"
              />
            </label>
          )}

          <div className="grid grid-cols-2 gap-2.5">
            <label className="block space-y-1">
              <span style={{ color: 'var(--pf-text-secondary)' }}>版本状态（可选）</span>
              <select
                value={uploadLabel}
                onChange={(e) => onChangeLabel(e.target.value)}
                className="pf-input w-full px-2 py-1.5 text-xs cursor-pointer"
              >
                {VERSION_LABELS.map((lb) => (
                  <option key={lb || '__empty__'} value={lb}>
                    {lb || '不标记'}
                  </option>
                ))}
              </select>
            </label>
            <label className="block space-y-1">
              <span style={{ color: 'var(--pf-text-secondary)' }}>MasterGo 链接（可选）</span>
              <input
                type="url"
                value={uploadMasterGoUrl}
                onChange={(e) => onChangeMasterGoUrl(e.target.value)}
                placeholder="https://mastergo.com/..."
                className="pf-input w-full px-2.5 py-1.5 text-xs"
              />
            </label>
          </div>

          <label className="block space-y-1">
            <span style={{ color: 'var(--pf-text-secondary)' }}>变更说明（可选，80 字内）</span>
            <input
              type="text"
              value={uploadNote}
              onChange={(e) => onChangeNote(e.target.value)}
              maxLength={80}
              placeholder="例如：调整顶部导航间距、新增参数确认弹窗"
              className="pf-input w-full px-2.5 py-1.5 text-xs"
            />
          </label>
        </div>

        {/* SHA-256 duplicate notice */}
        {duplicateInfo && (
          <div
            className="rounded-xl border p-3 text-xs space-y-2"
            style={{
              borderColor: 'var(--pf-warn-border)',
              backgroundColor: 'var(--pf-warn-bg)',
              color: 'var(--pf-warn-text)',
            }}
          >
            <div className="flex items-start gap-2">
              <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
              <p className="leading-snug">{duplicateInfo.message}</p>
            </div>
            <div className="flex items-center justify-end gap-2">
              <button
                type="button"
                onClick={() => onJumpExistingDuplicate(duplicateInfo)}
                className="pf-btn px-2.5 py-1 text-[11px] cursor-pointer"
              >
                查看已有稿件
              </button>
              <button
                type="button"
                disabled={uploading}
                onClick={() => onSubmit(true)}
                className="pf-btn-primary px-2.5 py-1 text-[11px] cursor-pointer disabled:opacity-40"
              >
                仍然另存
              </button>
            </div>
          </div>
        )}

        <div className="flex items-center justify-end gap-2 pt-1">
          <button type="button" onClick={onCancel} className="pf-btn px-3 py-1.5 text-xs cursor-pointer">
            取消
          </button>
          <button
            type="button"
            disabled={uploading || !uploadFile}
            onClick={() => onSubmit(false)}
            className="pf-btn-primary px-4 py-1.5 text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-40"
          >
            {uploading ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Upload className="w-3.5 h-3.5" />}
            {uploading ? '上传中...' : '确认上传'}
          </button>
        </div>
      </div>
    </div>
  )
}
