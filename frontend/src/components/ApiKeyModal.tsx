import React, { useEffect, useState } from 'react'
import { CheckCircle2, KeyRound, Lock, ShieldCheck, Trash2, X } from 'lucide-react'
import { api } from '../api'
import type { UserApiKeyStatus } from '../types'

interface Props {
  open: boolean
  status: UserApiKeyStatus | null
  onClose: () => void
  onUpdated: (next: UserApiKeyStatus) => void
  onOpenAdminSettings?: () => void
}

export const ApiKeyModal: React.FC<Props> = ({
  open,
  status,
  onClose,
  onUpdated,
  onOpenAdminSettings,
}) => {
  const [apiKeyInput, setApiKeyInput] = useState('')
  const [saving, setSaving] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [error, setError] = useState('')
  const [successMsg, setSuccessMsg] = useState('')

  useEffect(() => {
    if (open) {
      setApiKeyInput('')
      setError('')
      setSuccessMsg('')
    }
  }, [open])

  if (!open) return null

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault()
    const trimmed = apiKeyInput.trim()
    if (trimmed.length < 8) {
      setError('请输入有效的个人 API Key（至少 8 位字符）')
      return
    }
    setSaving(true)
    setError('')
    setSuccessMsg('')
    try {
      const updated = await api.saveUserApiKey(trimmed)
      onUpdated(updated)
      setApiKeyInput('')
      setSuccessMsg(`个人密钥已加密保存（掩码：${updated.masked_key}）`)
    } catch (err) {
      setError(err instanceof Error ? err.message : '保存失败，请重试')
    } finally {
      setSaving(false)
    }
  }

  const handleDelete = async () => {
    setDeleting(true)
    setError('')
    setSuccessMsg('')
    try {
      await api.deleteUserApiKey()
      const fresh = await api.getUserApiKey()
      onUpdated(fresh)
      setSuccessMsg('已清除您的个人 API Key')
    } catch (err) {
      setError(err instanceof Error ? err.message : '清除失败')
    } finally {
      setDeleting(false)
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 backdrop-blur-sm"
      style={{ backgroundColor: 'var(--pf-bg-overlay)' }}
    >
      <div className="pf-popover w-full max-w-md flex flex-col overflow-hidden">
        {/* Header */}
        <div
          className="px-5 py-4 border-b flex items-center justify-between"
          style={{ borderColor: 'var(--pf-border)' }}
        >
          <div className="flex items-center gap-2.5">
            <div className="pf-btn-accent-soft w-8 h-8 flex items-center justify-center">
              <KeyRound className="w-4 h-4" />
            </div>
            <div>
              <h2 className="text-sm font-semibold" style={{ color: 'var(--pf-text)' }}>
                个人 API Key 配置（BYOK）
              </h2>
              <p className="text-[11px]" style={{ color: 'var(--pf-text-muted)' }}>
                按域账号独立 Fernet 加密托管，跨终端自动复用
              </p>
            </div>
          </div>
          <button type="button" onClick={onClose} className="pf-btn-ghost p-1.5 cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Body */}
        <form onSubmit={handleSave} className="p-5 space-y-4">
          <div className="pf-card p-3.5 flex items-center justify-between gap-3">
            <div className="flex items-center gap-2.5 min-w-0">
              <Lock className="w-4 h-4 shrink-0" style={{ color: 'var(--pf-accent)' }} />
              <div className="min-w-0">
                <div className="text-[11px]" style={{ color: 'var(--pf-text-muted)' }}>
                  平台当前锁定主力模型（只读）
                </div>
                <div className="text-xs font-mono font-semibold truncate" style={{ color: 'var(--pf-text)' }}>
                  {status?.locked_model || 'deepseek-flash'}
                </div>
              </div>
            </div>
            <span className="pf-pill-info px-2 py-0.5 rounded text-[10px] whitespace-nowrap shrink-0">
              {status?.engine_type === 'dsh_cli'
                ? 'DSH CLI'
                : status?.engine_type === 'cc_cli'
                  ? 'Claude CLI'
                  : 'DSH Gateway'}
            </span>
          </div>

          <div
            className="p-3.5 rounded-lg border flex items-center justify-between gap-2"
            style={{ backgroundColor: 'var(--pf-bg-subtle)', borderColor: 'var(--pf-border)' }}
          >
            <div className="min-w-0">
              <div className="text-[11px]" style={{ color: 'var(--pf-text-muted)' }}>
                当前个人密钥状态
              </div>
              {status?.configured ? (
                <div
                  className="mt-0.5 flex items-center gap-1.5 text-xs font-mono"
                  style={{ color: 'var(--pf-success-text)' }}
                >
                  <CheckCircle2 className="w-3.5 h-3.5 shrink-0" />
                  <span>已配置 · {status.masked_key}</span>
                </div>
              ) : (
                <div className="mt-0.5 text-xs" style={{ color: 'var(--pf-warn-text)' }}>
                  尚未配置个人 API Key（提交生成前需先配置）
                </div>
              )}
            </div>
            {status?.configured && (
              <button
                type="button"
                onClick={handleDelete}
                disabled={deleting}
                className="pf-pill-danger px-2.5 py-1 rounded text-[11px] flex items-center gap-1 cursor-pointer whitespace-nowrap shrink-0"
              >
                <Trash2 className="w-3 h-3" />
                {deleting ? '清除中...' : '清除'}
              </button>
            )}
          </div>

          <div className="space-y-1.5">
            <label className="text-xs font-medium" style={{ color: 'var(--pf-text-secondary)' }}>
              {status?.configured ? '更新个人 API Key' : '输入个人 API Key'}
            </label>
            <input
              type="password"
              autoComplete="off"
              value={apiKeyInput}
              onChange={(e) => setApiKeyInput(e.target.value)}
              placeholder="sk-..."
              className="pf-input w-full px-3.5 py-2.5 text-xs font-mono"
            />
          </div>

          <div className="pf-pill-success flex items-start gap-2 text-[11px] rounded-lg px-3 py-2">
            <ShieldCheck className="w-4 h-4 shrink-0 mt-0.5" />
            <span>
              您的密钥在服务端经 Fernet 对称加密后独立存库，界面永不回显明文，其他用户无法访问。
            </span>
          </div>

          {error && <div className="pf-pill-danger text-xs rounded-lg px-3 py-2">{error}</div>}
          {successMsg && <div className="pf-pill-success text-xs rounded-lg px-3 py-2">{successMsg}</div>}

          <div
            className="pt-3 flex items-center justify-between gap-2 border-t"
            style={{ borderColor: 'var(--pf-border)' }}
          >
            {onOpenAdminSettings ? (
              <button
                type="button"
                onClick={() => {
                  onClose()
                  onOpenAdminSettings()
                }}
                className="text-[11px] transition cursor-pointer whitespace-nowrap"
                style={{ color: 'var(--pf-text-muted)' }}
              >
                网关/高级参数设置
              </button>
            ) : (
              <span />
            )}
            <div className="flex items-center gap-2">
              <button type="button" onClick={onClose} className="pf-btn px-3.5 py-2 text-xs cursor-pointer whitespace-nowrap">
                关闭
              </button>
              <button
                type="submit"
                disabled={saving || !apiKeyInput.trim()}
                className="pf-btn-primary px-4 py-2 text-xs font-medium disabled:opacity-45 cursor-pointer whitespace-nowrap"
              >
                {saving ? '加密保存中...' : '保存个人 Key'}
              </button>
            </div>
          </div>
        </form>
      </div>
    </div>
  )
}
