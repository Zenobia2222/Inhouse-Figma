import React, { useEffect, useMemo, useRef, useState } from 'react'
import { AlertTriangle, CheckCircle2, Cpu, KeyRound, Loader2, RefreshCw, SlidersHorizontal, Trash2, X, Zap } from 'lucide-react'
import { api } from '../api'
import type { HarnessSettings, ModelProbeOut, UserApiKeyStatus } from '../types'

interface Props {
  open: boolean
  status: UserApiKeyStatus | null
  focusSection?: 'mastergo' | null
  onClose: () => void
  onUpdated: (next: UserApiKeyStatus) => void
}

type TabId = 'conn' | 'gen'
type ProbeTarget = 'generation' | 'deconstruct'
type ProbeProtocol = 'anthropic' | 'openai'

const defaultProtocols: Record<ProbeTarget, ProbeProtocol> = { generation: 'anthropic', deconstruct: 'anthropic' }

const DEFAULT_FIDELITY_TARGET = 85

const FALLBACK_HARNESS: HarnessSettings = {
  gen_max_output_tokens: 100000,
  gen_timeout_seconds: 1800,
  gen_v0_rsi_max_rounds: 2,
  gen_v0_rsi_target_score: DEFAULT_FIDELITY_TARGET,
  gen_allowed_tools: 'Read,Write,Edit,Glob,Grep',
  gen_file_layout: 'four_files',
  gen_early_stop: true,
  gen_thinking_tokens: 0,
  gen_small_model: '',
  gen_extra_prompt: '',
  dc_gateway_base_url: '',
  dc_extra_prompt: '',
}

const CC_TOOLS = ['Read', 'Write', 'Edit', 'MultiEdit', 'Glob', 'Grep', 'LS', 'TodoWrite']

const label = { color: 'var(--pf-text-secondary)' } as const
const muted = { color: 'var(--pf-text-muted)' } as const

const FieldBox: React.FC<{ title: string; hint?: string; children: React.ReactNode }> = ({ title, hint, children }) => (
  <div className="space-y-1">
    <label className="text-xs font-medium block" style={label}>
      {title}
    </label>
    {children}
    {hint && (
      <p className="text-[10px] leading-snug" style={muted}>
        {hint}
      </p>
    )}
  </div>
)

const NumInput: React.FC<{
  value: number
  onChange: (n: number) => void
  step?: number
  min?: number
  max?: number
}> = ({ value, onChange, step = 1, min, max }) => (
  <input
    type="number"
    value={Number.isFinite(value) ? value : 0}
    step={step}
    min={min}
    max={max}
    onChange={(e) => onChange(Number(e.target.value))}
    className="pf-input w-full px-3 py-1.5 text-xs font-mono"
  />
)

const Toggle: React.FC<{ checked: boolean; onChange: (v: boolean) => void; text: string; hint?: string }> = ({
  checked,
  onChange,
  text,
  hint,
}) => (
  <label className="flex items-start gap-2 cursor-pointer select-none">
    <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} className="mt-0.5" />
    <span>
      <span className="text-xs font-medium block" style={label}>
        {text}
      </span>
      {hint && (
        <span className="text-[10px] leading-snug block" style={muted}>
          {hint}
        </span>
      )}
    </span>
  </label>
)

export const ApiKeyModal: React.FC<Props> = ({ open, status, focusSection, onClose, onUpdated }) => {
  const [tab, setTab] = useState<TabId>('conn')
  const [highlightMg, setHighlightMg] = useState(false)
  const mgSectionRef = useRef<HTMLElement | null>(null)
  const [apiKeyInput, setApiKeyInput] = useState('')
  const [gatewayInput, setGatewayInput] = useState('')
  const [genModel, setGenModel] = useState('')
  const [dcKeyInput, setDcKeyInput] = useState('')
  const [dcModel, setDcModel] = useState('')
  const [mgTokenInput, setMgTokenInput] = useState('')
  const [h, setH] = useState<HarnessSettings>(FALLBACK_HARNESS)
  const [genModels, setGenModels] = useState<string[]>([])
  const [dcModels, setDcModels] = useState<string[]>([])
  const [probeBusy, setProbeBusy] = useState<string>('')
  const [protocols, setProtocols] = useState(defaultProtocols)
  const [genProbeMsg, setGenProbeMsg] = useState<ModelProbeOut | null>(null)
  const [dcProbeMsg, setDcProbeMsg] = useState<ModelProbeOut | null>(null)
  const [saving, setSaving] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [error, setError] = useState('')
  const [successMsg, setSuccessMsg] = useState('')

  const defaults = status?.harness_defaults || FALLBACK_HARNESS
  const isCodexEngine = !status?.engine_type || status.engine_type === 'codex_cli'
  const effectiveModel = status?.effective_settings?.effective_model || status?.locked_model || ''
  const defaultModel = status?.effective_settings?.default_model || status?.locked_model || ''
  const effectiveDcModel =
    status?.effective_settings?.effective_deconstruct_model ||
    status?.deconstruct_model ||
    effectiveModel
  const defaultDcModel =
    status?.effective_settings?.default_deconstruct_model || effectiveDcModel

  useEffect(() => {
    if (open) {
      setTab('conn')
      setApiKeyInput('')
      setDcKeyInput('')
      setMgTokenInput('')
      setGatewayInput(status?.gateway_base_url || '')
      setGenModel(status?.effective_settings?.explicit_model ?? status?.preferred_model ?? '')
      setDcModel(status?.effective_settings?.explicit_deconstruct_model ?? '')
      setH({ ...FALLBACK_HARNESS, ...(status?.harness || {}) })
      setGenModels([])
      setDcModels([])
      setProtocols(defaultProtocols)
      setGenProbeMsg(null)
      setDcProbeMsg(null)
      setError('')
      setSuccessMsg('')
      if (focusSection === 'mastergo') {
        setHighlightMg(true)
        window.setTimeout(() => {
          mgSectionRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' })
        }, 60)
        window.setTimeout(() => setHighlightMg(false), 2600)
      } else {
        setHighlightMg(false)
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, focusSection])

  const toolSet = useMemo(() => new Set(h.gen_allowed_tools.split(',').map((t) => t.trim()).filter(Boolean)), [h.gen_allowed_tools])

  if (!open) return null

  const setHK = <K extends keyof HarnessSettings>(k: K, v: HarnessSettings[K]) => setH((prev) => ({ ...prev, [k]: v }))

  const toggleTool = (t: string) => {
    const next = new Set(toolSet)
    if (next.has(t)) next.delete(t)
    else next.add(t)
    setHK('gen_allowed_tools', CC_TOOLS.filter((x) => next.has(x)).join(',') || 'Read,Write,Edit,Glob,Grep')
  }

  const runProbe = async (target: ProbeTarget, mode: 'list' | 'test') => {
    const key = target === 'generation' ? apiKeyInput.trim() : dcKeyInput.trim() || undefined
    const gw = target === 'generation' ? gatewayInput.trim() : h.dc_gateway_base_url.trim() || gatewayInput.trim()
    const model =
      target === 'generation'
        ? genModel.trim() || effectiveModel
        : dcModel.trim() || effectiveDcModel
    if (mode === 'test' && !model) {
      const msg: ModelProbeOut = { ok: false, models: [], latency_ms: 0, protocol: '', message: '请先填写模型名' }
      target === 'generation' ? setGenProbeMsg(msg) : setDcProbeMsg(msg)
      return
    }
    setProbeBusy(`${target}-${mode}`)
    try {
      const res = await api.probeModels({
        target,
        api_key: key || undefined,
        gateway_base_url: gw || undefined,
        model: mode === 'test' ? model : undefined,
        protocol: protocols[target],
      })
      if (target === 'generation') {
        setGenProbeMsg(res)
        if (res.models.length) setGenModels(res.models)
      } else {
        setDcProbeMsg(res)
        if (res.models.length) setDcModels(res.models)
      }
    } catch (err) {
      const msg: ModelProbeOut = {
        ok: false,
        models: [],
        latency_ms: 0,
        protocol: '',
        message: err instanceof Error ? err.message : '探测失败',
      }
      target === 'generation' ? setGenProbeMsg(msg) : setDcProbeMsg(msg)
    } finally {
      setProbeBusy('')
    }
  }

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault()
    const trimmed = apiKeyInput.trim()
    const mgTrimmed = mgTokenInput.trim()
    if (!status?.configured && trimmed.length < 8 && !mgTrimmed) {
      setError('首次保存请输入有效的个人 API Key（至少 8 位字符）或 MasterGo 令牌')
      setTab('conn')
      return
    }
    if (trimmed && trimmed.length < 8) {
      setError('API Key 长度至少 8 位字符')
      return
    }
    setSaving(true)
    setError('')
    setSuccessMsg('')
    try {
      const updated = await api.saveUserApiKey({
        ...(trimmed ? { api_key: trimmed } : {}),
        ...(dcKeyInput.trim() ? { deconstruct_api_key: dcKeyInput.trim() } : {}),
        ...(mgTrimmed ? { mastergo_token: mgTrimmed } : {}),
        preferred_model: genModel.trim(),
        deconstruct_model: dcModel.trim(),
        gateway_base_url: gatewayInput.trim(),
        harness: h,
      })
      onUpdated(updated)
      setApiKeyInput('')
      setDcKeyInput('')
      setMgTokenInput('')
      setH({ ...FALLBACK_HARNESS, ...(updated.harness || {}) })
      const savedEffectiveModel =
        updated.effective_settings?.effective_model || updated.locked_model
      const savedEffectiveDcModel =
        updated.effective_settings?.effective_deconstruct_model ||
        updated.deconstruct_model ||
        savedEffectiveModel
      setSuccessMsg(
        `已保存 · 网关=${updated.effective_gateway_base_url} · 生成模型=${savedEffectiveModel} · 拆图元=${savedEffectiveDcModel} · MasterGo=${updated.mastergo_token_configured ? '已配置' : '未配置'}`,
      )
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
      setSuccessMsg('已清除您的个人 API Key 及全部个人配置')
    } catch (err) {
      setError(err instanceof Error ? err.message : '清除失败')
    } finally {
      setDeleting(false)
    }
  }

  const clearDcKey = async () => {
    setSaving(true)
    setError('')
    try {
      const updated = await api.saveUserApiKey({ clear_deconstruct_key: true })
      onUpdated(updated)
      setSuccessMsg('已清除拆图元独立 Key，将回退使用主 Key')
    } catch (err) {
      setError(err instanceof Error ? err.message : '清除失败')
    } finally {
      setSaving(false)
    }
  }

  const clearMgToken = async () => {
    setSaving(true)
    setError('')
    try {
      const updated = await api.saveUserApiKey({ clear_mastergo_token: true })
      onUpdated(updated)
      setMgTokenInput('')
      setSuccessMsg('已清除个人 MasterGo 访问令牌')
    } catch (err) {
      setError(err instanceof Error ? err.message : '清除失败')
    } finally {
      setSaving(false)
    }
  }

  const probeBadge = (msg: ModelProbeOut | null) =>
    msg && (
      <div
        className={`${msg.ok ? 'pf-pill-success' : 'pf-pill-danger'} text-[11px] rounded-md px-2.5 py-1.5 break-all`}
      >
        {msg.ok ? '✓ ' : '✗ '}
        {msg.message.includes('gateway_concurrency_limit')
          ? `网关账号已达到并发上限（HTTP 429），请等待其他任务结束后重试。${msg.message}`
          : msg.message}
        {msg.ok && msg.protocol && ` · ${msg.latency_ms}ms · 协议 ${msg.protocol}`}
      </div>
    )

  const probeButtons = (target: ProbeTarget) => (
    <div className="flex flex-wrap items-center gap-1.5">
      <label className="flex items-center gap-1.5 text-[11px]" style={label}>
        测试协议
        <select
          className="pf-input px-2 py-1"
          value={protocols[target]}
          disabled={!!probeBusy}
          onChange={(event) => {
            setProtocols({ ...protocols, [target]: event.target.value as ProbeProtocol })
            target === 'generation' ? setGenProbeMsg(null) : setDcProbeMsg(null)
          }}
        >
          <option value="anthropic">Anthropic</option>
          <option value="openai">OpenAI</option>
        </select>
      </label>
      <button
        type="button"
        onClick={() => runProbe(target, 'list')}
        disabled={!!probeBusy}
        className="pf-btn px-2 py-1 text-[11px] flex items-center gap-1 cursor-pointer disabled:opacity-50 whitespace-nowrap"
      >
        {probeBusy === `${target}-list` ? <Loader2 className="w-3 h-3 animate-spin" /> : <RefreshCw className="w-3 h-3" />}
        获取网关模型列表
      </button>
      <button
        type="button"
        onClick={() => runProbe(target, 'test')}
        disabled={!!probeBusy}
        className="pf-btn px-2 py-1 text-[11px] flex items-center gap-1 cursor-pointer disabled:opacity-50 whitespace-nowrap"
      >
        {probeBusy === `${target}-test` ? <Loader2 className="w-3 h-3 animate-spin" /> : <Zap className="w-3 h-3" />}
        测试连通
      </button>
      <p className="w-full text-[10px]" style={muted}>协议选择仅用于连通测试。当前原型生成、SFS 与异步拆图元统一走 Codex CLI（OpenAI Responses API），轻量直调兼容 OpenAI / Anthropic 协议。</p>
    </div>
  )

  const tabBtn = (id: TabId, text: string, icon: React.ReactNode) => (
    <button
      type="button"
      onClick={() => setTab(id)}
      className={`px-3 py-1.5 text-xs flex items-center gap-1.5 cursor-pointer transition ${
        tab === id ? 'pf-seg-active font-medium' : 'pf-seg-idle'
      }`}
    >
      {icon}
      {text}
    </button>
  )

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 backdrop-blur-sm"
      style={{ backgroundColor: 'var(--pf-bg-overlay)' }}
    >
      <div className="pf-popover w-full max-w-3xl max-h-[92vh] flex flex-col overflow-hidden">
        {/* Header */}
        <div className="px-5 py-3.5 border-b flex items-center justify-between" style={{ borderColor: 'var(--pf-border)' }}>
          <div className="flex items-center gap-2.5">
            <div className="pf-btn-accent-soft w-8 h-8 flex items-center justify-center">
              <KeyRound className="w-4 h-4" />
            </div>
            <div>
              <h2 className="text-sm font-semibold" style={{ color: 'var(--pf-text)' }}>
                个人 API / 模型 / Harness 配置
              </h2>
              <p className="text-[11px]" style={muted}>
                按域账号加密托管；生成与拆图元可分别配置不同的 Key、网关与模型
              </p>
            </div>
          </div>
          <button type="button" onClick={onClose} className="pf-btn-ghost p-1.5 cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>

        <form onSubmit={handleSave} className="flex-1 min-h-0 flex flex-col">
          <div className="px-5 pt-3">
            <div className="pf-seg-track inline-flex p-0.5">
              {tabBtn('conn', '连接与模型', <KeyRound className="w-3.5 h-3.5" />)}
              {tabBtn('gen', '原型生成 Harness', <SlidersHorizontal className="w-3.5 h-3.5" />)}
            </div>
          </div>

          <div className="flex-1 min-h-0 overflow-y-auto px-5 py-4 space-y-4">
            {/* ===== Tab 1: connection & models ===== */}
            {tab === 'conn' && (
              <>
                <div
                  className="p-3 rounded-lg border flex flex-wrap items-center justify-between gap-2"
                  style={{ backgroundColor: 'var(--pf-bg-subtle)', borderColor: 'var(--pf-border)' }}
                >
                  <div className="flex flex-wrap items-center gap-2 min-w-0 text-[11px]">
                    <span
                      className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full font-mono ${
                        status?.configured ? 'pf-pill-success' : 'pf-pill-warn'
                      }`}
                    >
                      {status?.configured ? <CheckCircle2 className="w-3 h-3" /> : null}
                      LLM Key: {status?.configured ? status.masked_key : '未配置'}
                    </span>
                    <span
                      className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full font-mono ${
                        status?.deconstruct_key_masked || status?.configured ? 'pf-pill-success' : 'pf-pill-warn'
                      }`}
                    >
                      拆图元: {status?.deconstruct_key_masked || (status?.configured ? '复用主 Key' : '未配置')}
                    </span>
                    <span
                      className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full font-mono ${
                        status?.mastergo_token_configured ? 'pf-pill-success' : 'pf-pill-warn'
                      }`}
                    >
                      {status?.mastergo_token_configured ? <CheckCircle2 className="w-3 h-3" /> : null}
                      MasterGo: {status?.mastergo_token_configured ? (status.mastergo_token_masked || '已配置') : '未配置'}
                    </span>
                  </div>
                  {status?.configured && (
                    <button
                      type="button"
                      onClick={handleDelete}
                      disabled={deleting}
                      className="pf-pill-danger px-2.5 py-1 rounded text-[11px] flex items-center gap-1 cursor-pointer whitespace-nowrap"
                    >
                      <Trash2 className="w-3 h-3" />
                      {deleting ? '清除中...' : '清除全部'}
                    </button>
                  )}
                </div>

                {/* Generation connection */}
                <section className="pf-card p-3.5 space-y-3">
                  <div className="text-xs font-semibold flex items-center gap-1.5" style={{ color: 'var(--pf-text)' }}>
                    <Cpu className="w-3.5 h-3.5" style={{ color: 'var(--pf-accent)' }} />
                    {isCodexEngine
                      ? '① 原型生成（Codex CLI · OpenAI Responses API）'
                      : '① 原型生成（Claude Code CLI · Anthropic /v1/messages）'}
                  </div>
                  <FieldBox title={status?.configured ? 'API Key（留空保持不变）' : 'API Key'}>
                    <input
                      type="password"
                      autoComplete="off"
                      value={apiKeyInput}
                      onChange={(e) => setApiKeyInput(e.target.value)}
                      placeholder={status?.configured ? '留空保持当前 Key，或粘贴新 sk-...' : 'sk-...'}
                      className="pf-input w-full px-3 py-2 text-xs font-mono"
                    />
                  </FieldBox>
                  <FieldBox
                    title="网关地址（Base URL）"
                    hint={`留空则使用服务器默认：${status?.effective_gateway_base_url || '—'}。末尾 /v1 会被自动处理。`}
                  >
                    <input
                      value={gatewayInput}
                      onChange={(e) => setGatewayInput(e.target.value)}
                      placeholder="https://your-gateway.com/v1"
                      className="pf-input w-full px-3 py-2 text-xs font-mono"
                    />
                  </FieldBox>
                  <FieldBox
                    title="生成模型（留空使用系统默认）"
                    hint={`系统默认：${defaultModel || '—'} · 当前生效：${effectiveModel || '—'}。留空时不覆写个人偏好。`}
                  >
                    <input
                      list="pf-gen-models"
                      value={genModel}
                      onChange={(e) => setGenModel(e.target.value)}
                      placeholder={defaultModel ? `留空默认使用 ${defaultModel}` : '留空使用系统默认模型'}
                      className="pf-input w-full px-3 py-2 text-xs font-mono"
                    />
                    <datalist id="pf-gen-models">
                      {genModels.map((m) => (
                        <option key={m} value={m} />
                      ))}
                    </datalist>
                  </FieldBox>
                  {probeButtons('generation')}
                  {probeBadge(genProbeMsg)}
                  {genModels.length > 0 && (
                    <div className="flex flex-wrap gap-1 max-h-24 overflow-y-auto">
                      {genModels.map((m) => (
                        <button
                          type="button"
                          key={m}
                          onClick={() => setGenModel(m)}
                          className={`px-1.5 py-0.5 rounded text-[10px] font-mono cursor-pointer ${
                            m === genModel ? 'pf-btn-accent-soft' : 'pf-btn'
                          }`}
                        >
                          {m}
                        </button>
                      ))}
                    </div>
                  )}
                </section>

                {/* Deconstruct connection */}
                <section className="pf-card p-3.5 space-y-3">
                  <div className="text-xs font-semibold flex items-center gap-1.5" style={{ color: 'var(--pf-text)' }}>
                    <Cpu className="w-3.5 h-3.5" style={{ color: 'var(--pf-accent)' }} />
                    ② 拆图元识别（Codex CLI 异步拆解 · 可独立配置模型/网关）
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <FieldBox
                      title={
                        status?.deconstruct_key_masked
                          ? `独立 Key（已配置 ${status.deconstruct_key_masked}）`
                          : '独立 Key（可选，留空复用主 Key）'
                      }
                    >
                      <input
                        type="password"
                        autoComplete="off"
                        value={dcKeyInput}
                        onChange={(e) => setDcKeyInput(e.target.value)}
                        placeholder="例如 Codex/GPT 的 Key"
                        className="pf-input w-full px-3 py-2 text-xs font-mono"
                      />
                      {status?.deconstruct_key_masked && (
                        <button
                          type="button"
                          onClick={clearDcKey}
                          className="text-[10px] cursor-pointer underline"
                          style={{ color: 'var(--pf-danger-text)' }}
                        >
                          清除独立 Key
                        </button>
                      )}
                    </FieldBox>
                    <FieldBox title="独立网关地址（可选）" hint="留空复用上方网关">
                      <input
                        value={h.dc_gateway_base_url}
                        onChange={(e) => setHK('dc_gateway_base_url', e.target.value)}
                        placeholder="https://..."
                        className="pf-input w-full px-3 py-2 text-xs font-mono"
                      />
                    </FieldBox>
                  </div>
                  <FieldBox
                    title="拆图元视觉模型"
                    hint={`需支持图片输入（Vision）。留空自动使用系统默认（${defaultDcModel || '跟随主模型'}）。`}
                  >
                    <input
                      list="pf-dc-models"
                      value={dcModel}
                      onChange={(e) => setDcModel(e.target.value)}
                      placeholder={
                        defaultDcModel
                          ? `留空使用系统默认：${defaultDcModel}`
                          : '如 gpt-5.4 / glm-5.4'
                      }
                      className="pf-input w-full px-3 py-2 text-xs font-mono"
                    />
                    <datalist id="pf-dc-models">
                      {dcModels.map((m) => (
                        <option key={m} value={m} />
                      ))}
                    </datalist>
                  </FieldBox>
                  {probeButtons('deconstruct')}
                  {probeBadge(dcProbeMsg)}
                  {dcModels.length > 0 && (
                    <div className="flex flex-wrap gap-1 max-h-24 overflow-y-auto">
                      {dcModels.map((m) => (
                        <button
                          type="button"
                          key={m}
                          onClick={() => setDcModel(m)}
                          className={`px-1.5 py-0.5 rounded text-[10px] font-mono cursor-pointer ${
                            m === dcModel ? 'pf-btn-accent-soft' : 'pf-btn'
                          }`}
                        >
                          {m}
                        </button>
                      ))}
                    </div>
                  )}
                </section>

                {/* MasterGo Personal Access Token (Phase 5) */}
                <section
                  ref={mgSectionRef}
                  className={`pf-card p-3.5 space-y-3 transition-shadow ${
                    highlightMg ? 'ring-2 ring-[var(--pf-accent)]' : ''
                  }`}
                >
                  <div className="text-xs font-semibold flex items-center justify-between gap-2" style={{ color: 'var(--pf-text)' }}>
                    <span className="flex items-center gap-1.5">
                      <KeyRound className="w-3.5 h-3.5" style={{ color: 'var(--pf-accent)' }} />
                      ③ MasterGo 个人访问令牌（直连导入设计稿）
                    </span>
                    {status?.mastergo_token_configured && (
                      <span
                        className="text-[10px] font-mono px-2 py-0.5 rounded-full"
                        style={{ backgroundColor: 'var(--pf-accent-soft)', color: 'var(--pf-accent)' }}
                      >
                        已配置 {status.mastergo_token_masked || '****'}
                      </span>
                    )}
                  </div>
                  <FieldBox
                    title={
                      status?.mastergo_token_configured
                        ? '更新个人令牌（留空保持当前已加密令牌不变）'
                        : 'MasterGo 个人访问令牌（Fernet 加密保存，绝不回显明文）'
                    }
                    hint="获取方式：登录 MasterGo → 个人设置 → 安全设置 → 生成个人访问令牌（Personal Access Token）。"
                  >
                    <input
                      type="password"
                      autoComplete="off"
                      value={mgTokenInput}
                      onChange={(e) => setMgTokenInput(e.target.value)}
                      placeholder="粘贴您的 MasterGo Personal Access Token"
                      className="pf-input w-full px-3 py-2 text-xs font-mono"
                    />
                    {status?.mastergo_token_configured && (
                      <button
                        type="button"
                        onClick={clearMgToken}
                        disabled={saving}
                        className="text-[10px] cursor-pointer underline"
                        style={{ color: 'var(--pf-danger-text)' }}
                      >
                        清空 MasterGo 令牌
                      </button>
                    )}
                  </FieldBox>
                </section>
              </>
            )}

            {/* ===== Tab 2: generation harness ===== */}
            {tab === 'gen' && (
              <section className="space-y-4">
                {isCodexEngine && (
                  <div
                    className="flex items-start gap-2 rounded-lg border px-3 py-2.5 text-xs leading-relaxed"
                    style={{
                      backgroundColor: 'var(--pf-warn-bg)',
                      borderColor: 'var(--pf-warn-border)',
                      color: 'var(--pf-warn-text)',
                    }}
                  >
                    <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
                    <span>
                      当前后端运行在统一 Codex CLI Harness 模式，仅展示生效中的超时、布局与 V0 视觉精修参数；旧版 Claude 专属参数已隐藏并保持向后兼容，冻结提示词契约请在「提示词配置中心」查看。
                    </span>
                  </div>
                )}

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <FieldBox title="单轮硬超时（秒）" hint="上限 3600 秒，超时终止并回滚到上一版">
                    <NumInput value={h.gen_timeout_seconds} min={30} max={3600} onChange={(n) => setHK('gen_timeout_seconds', n)} />
                  </FieldBox>
                  <FieldBox title="文件产出方式" hint="4 文件拆写可防单次输出截断；单文件适合小页面">
                    <select
                      value={h.gen_file_layout}
                      onChange={(e) => setHK('gen_file_layout', e.target.value as HarnessSettings['gen_file_layout'])}
                      className="pf-input w-full px-3 py-2 text-xs"
                    >
                      <option value="four_files">4 文件拆写（styles/data/app/index）</option>
                      <option value="single_file">单个自包含 index.html</option>
                    </select>
                  </FieldBox>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <FieldBox
                    title="V0 视觉约束精修轮数（0=关 / 1=仅质检 / 2-3=检查精修）"
                    hint="默认 2 轮，最多 4 轮。首次生成或重构 V1 时进行渲染、像素对比和视觉质检。"
                  >
                    <NumInput
                      value={h.gen_v0_rsi_max_rounds ?? 2}
                      min={0}
                      max={4}
                      step={1}
                      onChange={(n) => setHK('gen_v0_rsi_max_rounds', Math.max(0, Math.min(4, Math.round(n))))}
                    />
                  </FieldBox>
                  <FieldBox
                    title="V0 目标保真度红线（%）"
                    hint="综合保真度（像素量化 + 视觉评审）达到该分数且零硬伤时提前收敛"
                  >
                    <NumInput
                      value={h.gen_v0_rsi_target_score ?? DEFAULT_FIDELITY_TARGET}
                      min={70}
                      max={99}
                      step={1}
                      onChange={(n) => setHK('gen_v0_rsi_target_score', Math.max(70, Math.min(99, Math.round(n))))}
                    />
                  </FieldBox>
                </div>

                {!isCodexEngine && (
                  <>
                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                      <FieldBox title="单步最大输出 tokens" hint="上限 128000，受模型/网关硬顶限制">
                        <NumInput value={h.gen_max_output_tokens} min={1024} max={128000} onChange={(n) => setHK('gen_max_output_tokens', n)} />
                      </FieldBox>
                      <FieldBox title="思考预算 tokens" hint="0=不设置；>0 写入思考预算">
                        <NumInput value={h.gen_thinking_tokens} min={0} max={64000} step={1024} onChange={(n) => setHK('gen_thinking_tokens', n)} />
                      </FieldBox>
                      <FieldBox title="后台小模型（可选）" hint="留空=与生成模型相同">
                        <input
                          value={h.gen_small_model}
                          onChange={(e) => setHK('gen_small_model', e.target.value)}
                          className="pf-input w-full px-3 py-2 text-xs font-mono"
                          placeholder="留空即可"
                        />
                      </FieldBox>
                    </div>

                    <Toggle
                      checked={h.gen_early_stop}
                      onChange={(v) => setHK('gen_early_stop', v)}
                      text="落盘即结束（防循环微调）"
                      hint="开启：写完文件立刻收尾；关闭：允许模型自检一次后再结束（更慢但可能更精致）"
                    />

                    <FieldBox title="工具白名单（Bash / 联网工具不可选）">
                      <div className="flex flex-wrap gap-x-4 gap-y-1.5">
                        {CC_TOOLS.map((t) => (
                          <label key={t} className="flex items-center gap-1.5 text-xs cursor-pointer" style={label}>
                            <input type="checkbox" checked={toolSet.has(t)} onChange={() => toggleTool(t)} />
                            <span className="font-mono">{t}</span>
                          </label>
                        ))}
                      </div>
                    </FieldBox>
                  </>
                )}
              </section>
            )}


            {error && <div className="pf-pill-danger text-xs rounded-lg px-3 py-2 break-all">{error}</div>}
            {successMsg && <div className="pf-pill-success text-xs rounded-lg px-3 py-2 break-all">{successMsg}</div>}
          </div>

          <div className="px-5 py-3 border-t flex items-center justify-between gap-2" style={{ borderColor: 'var(--pf-border)' }}>
            <button
              type="button"
              onClick={() => setH({ ...defaults })}
              className="pf-btn px-3 py-2 text-[11px] cursor-pointer whitespace-nowrap"
              title="仅重置表单中的 Harness 参数（需点保存生效）"
            >
              Harness 恢复默认
            </button>
            <div className="flex items-center gap-2">
              <button type="button" onClick={onClose} className="pf-btn px-3.5 py-2 text-xs cursor-pointer whitespace-nowrap">
                关闭
              </button>
              <button
                type="submit"
                disabled={saving || (!status?.configured && !apiKeyInput.trim() && !mgTokenInput.trim())}
                className="pf-btn-primary px-4 py-2 text-xs font-medium disabled:opacity-45 cursor-pointer whitespace-nowrap"
              >
                {saving ? '保存中...' : '保存全部配置'}
              </button>
            </div>
          </div>
        </form>
      </div>
    </div>
  )
}
