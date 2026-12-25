import type { DesignAsset, DesignAssetVersion } from '../../types'

export interface PickedLibraryDesign {
  asset: DesignAsset
  version: DesignAssetVersion
}

export interface DuplicatePrompt {
  message: string
  existing_asset_id: string
  existing_project_id: string
  existing_version_id: string
  existing_version_num: number
  retryAction: 'create' | 'append'
}

export const VERSION_LABELS = ['', '评审中', '已定稿', '临时草稿'] as const

export function formatSize(bytes: number): string {
  if (!bytes || bytes <= 0) return '—'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
}

export function formatDate(iso: string): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

export function versionLabelStyle(label?: string | null): { dot: string; text: string; bg: string } | null {
  if (!label) return null
  if (label === '已定稿') {
    return { dot: '#10b981', text: '#10b981', bg: 'rgba(16, 185, 129, 0.12)' }
  }
  if (label === '评审中') {
    return { dot: '#3b82f6', text: '#3b82f6', bg: 'rgba(59, 130, 246, 0.12)' }
  }
  return { dot: '#94a3b8', text: 'var(--pf-text-muted)', bg: 'var(--pf-bg-subtle)' }
}
