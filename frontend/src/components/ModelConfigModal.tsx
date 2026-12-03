import React, { useEffect, useState } from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  Cpu,
  Eye,
  EyeOff,
  KeyRound,
  Loader2,
  PlugZap,
  ShieldCheck,
  X,
} from 'lucide-react'
import { api } from '../api'
import type { ApiProtocol, EngineType, ModelConfig, ModelGatewayTestOut } from '../types'

interface ModelConfigModalProps {
  open: boolean
  config: ModelConfig | null
  onClose: () => void
  onSave: (payload: {
    engine_type: EngineType
    protocol: ApiProtocol
    model_name: string
    gateway_base_url: string
    supports_vision: boolean
    max_tokens: number
    timeout_seconds: number
    temperature: string
    api_key?: string
  }) => Promise<void>
}

const PRESETS = [
  {
    label: '本地测试网关 (localhost · deepseek-flash)',
    engine_type: 'dsh_gateway' as EngineType,
    protocol: 'chat-completions' as ApiProtocol,
    gateway_base_url: 'http://localhost:3000/v1',
    model_name: 'deepseek-flash',
    supports_vision: true,
  },
  {
    label: '公司内网网关 (OpenAI 兼容)',
    engine_type: 'dsh_gateway' as EngineType,
    protocol: 'chat-completions' as ApiProtocol,
    gateway_base_url: 'https://ai-gw.company.internal/v1',
    model_name: 'deepseek-v4.1-flash',
    supports_vision: true,
  },
  {
    label: 'Claude Code (CC 无头)',
    engine_type: 'cc_cli' as EngineType,
    protocol: 'anthropic-messages' as ApiProtocol,
    gateway_base_url: 'https://ai-gw.company.internal/v1',
    model_name: 'claude-sonnet-4-6',
    supports_vision: true,
  },
]

const ENGINES: Array<{ id: EngineType; name: string; desc: string }> = [
  {
    id: 'dsh_gateway',
    name: 'DSH 网关内置引擎 (推荐)',
    desc: '内置流式工具白名单、多模态双轨图元与多轮 Session 复用，直连内网 LLM 网关',
  },
  {
    id: 'dsh_cli',
    name: 'DSH CLI 无头进程',
    desc: '通过子进程调用宿主机安装的独立 DeepSeek Harness CLI',
  },
  {
    id: 'cc_cli',
    name: 'Claude Code (CC) 无头进程',
    desc: '通过 claude -p --output-format stream-json --allowedTools Read,Write,Edit 调用',
  },
]

export const ModelConfigModal: React.FC<ModelConfigModalProps> = ({
  open,
  config,
  onClose,
  onSave,
}) => {
  const [engineType, setEngineType] = useState<EngineType>('dsh_gateway')
  const [protocol, setProtocol] = useState<ApiProtocol>('chat-completions')
  const [modelName, setModelName] = useState('deepseek-flash')
  const [gatewayUrl, setGatewayUrl] = useState('http://localhost:3000/v1')
  const [supportsVision, setSupportsVision] = useState(true)
  const [maxTokens, setMaxTokens] = useState(16384)
  const [timeoutSeconds, setTimeoutSeconds] = useState(180)
  const [temperature, setTemperature] = useState('0.4')
  const [apiKeyInput, setApiKeyInput] = useState('')

  const [testing, setTesting] = useState(false)
  const [testResult, setTestResult] = useState<ModelGatewayTestOut | null>(null)
  const [saving, setSaving] = useState(false)
  const [showPlainTextPop, setShowPlainTextPop] = useState(false)

  useEffect(() => {
    if (open && config) {
      setEngineType(config.engine_type)
      setProtocol(config.protocol || 'chat-completions')
      setModelName(config.model_name)
      setGatewayUrl(config.gateway_base_url)
      setSupportsVision(config.supports_vision)
      setMaxTokens(config.max_tokens || 16384)
      setTimeoutSeconds(config.timeout_seconds || 180)
      setTemperature(config.temperature ?? '0.4')
      setApiKeyInput('')
      setTestResult(null)
      setShowPlainTextPop(false)
    }
  }, [open, config])

  if (!open) return null

  const handleTestGateway = async () => {
    if (!gatewayUrl.trim() || testing) return
    setTesting(true)
    setTestResult(null)
    try {
      const res = await api.testModelGateway({
        gateway_base_url: gatewayUrl.trim(),
        api_key: apiKeyInput.trim() || undefined,
      })
      setTestResult(res)
    } catch (err) {
      setTestResult({
        ok: false,
        latency_ms: 0,
        message: err instanceof Error ? err.message : '连接检测失败',
        models: [],
      })
    } finally {
      setTesting(false)
    }
  }

  const performSave = async () => {
    setSaving(true)
    try {
      await onSave({
        engine_type: engineType,
        protocol,
        model_name: modelName.trim(),
        gateway_base_url: gatewayUrl.trim(),
        supports_vision: supportsVision,
        max_tokens: Number(maxTokens) || 16384,
        timeout_seconds: Number(timeoutSeconds) || 180,
        temperature: temperature.trim(),
        ...(apiKeyInput.trim() ? { api_key: apiKeyInput.trim() } : {}),
      })
      setShowPlainTextPop(false)
      onClose()
    } finally {
      setSaving(false)
    }
  }

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    if (!modelName.trim() || !gatewayUrl.trim()) return
    // US-10: Mandatory Pop confirmation when saving with supports_vision = false
    if (!supportsVision) {
      setShowPlainTextPop(true)
      return
    }
    performSave()
  }

  return (
    <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4">
      <div className="w-full max-w-2xl max-h-[90vh] flex flex-col rounded-2xl bg-[#0e121d] border border-white/12 shadow-2xl shadow-black/80 overflow-hidden relative">
        {/* Header */}
        <div className="px-6 py-4 border-b border-white/[0.08] flex items-center justify-between shrink-0">
          <div className="flex items-center gap-3 min-w-0">
            <div className="w-9 h-9 rounded-xl bg-cyan-500/15 border border-cyan-400/30 flex items-center justify-center shrink-0">
              <Cpu className="w-4 h-4 text-cyan-300" />
            </div>
            <div className="min-w-0">
              <h2 className="text-base font-semibold text-white truncate">模型网关与 API 引擎配置</h2>
              <p className="text-xs text-slate-400 truncate">
                支持协议切换、在线探测模型列表、服务端密钥热更新与多模态视觉能力校验
              </p>
            </div>
          </div>
          <button
            onClick={onClose}
            className="p-2 rounded-xl text-slate-400 hover:text-white hover:bg-white/[0.07] cursor-pointer shrink-0"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="flex-1 min-h-0 flex flex-col">
          <div className="flex-1 overflow-y-auto p-6 space-y-5">
          {/* Quick Presets */}
          <div className="space-y-1.5">
            <label className="text-[11px] font-medium text-slate-400">快速预设</label>
            <div className="flex flex-wrap gap-2">
              {PRESETS.map((p) => (
                <button
                  key={p.label}
                  type="button"
                  onClick={() => {
                    setEngineType(p.engine_type)
                    setProtocol(p.protocol)
                    setGatewayUrl(p.gateway_base_url)
                    setModelName(p.model_name)
                    setSupportsVision(p.supports_vision)
                  }}
                  className="px-2.5 py-1 rounded-lg bg-white/[0.04] hover:bg-indigo-500/15 border border-white/[0.08] hover:border-indigo-400/40 text-[11px] text-slate-300 hover:text-indigo-200 transition cursor-pointer whitespace-nowrap"
                >
                  {p.label}
                </button>
              ))}
            </div>
          </div>

          {/* Engine Picker */}
          <div className="space-y-2">
            <label className="text-xs font-medium text-slate-300">Agent 执行引擎 (Harness)</label>
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
              {ENGINES.map((eng) => {
                const active = engineType === eng.id
                return (
                  <button
                    key={eng.id}
                    type="button"
                    onClick={() => setEngineType(eng.id)}
                    className={`text-left p-3 rounded-xl border transition cursor-pointer ${
                      active
                        ? 'bg-indigo-500/15 border-indigo-400/55 text-white'
                        : 'bg-[#090c14] border-white/[0.08] hover:border-white/20 text-slate-300'
                    }`}
                  >
                    <div className="text-xs font-medium">{eng.name}</div>
                    <div className="text-[10px] text-slate-400 mt-1 leading-relaxed">{eng.desc}</div>
                  </button>
                )
              })}
            </div>
          </div>

          {/* Protocol + Gateway URL + Live Test */}
          <div className="grid grid-cols-1 sm:grid-cols-12 gap-3.5">
            <div className="sm:col-span-5 space-y-1.5">
              <label className="text-xs font-medium text-slate-300">API 协议</label>
              <select
                value={protocol}
                onChange={(e) => setProtocol(e.target.value as ApiProtocol)}
                className="w-full px-3 py-2 rounded-xl bg-[#090c14] border border-white/10 text-xs text-white focus:outline-none focus:border-indigo-400"
              >
                <option value="chat-completions" className="bg-[#0e121d]">
                  OpenAI Chat Completions
                </option>
                <option value="responses" className="bg-[#0e121d]">
                  OpenAI Responses
                </option>
                <option value="anthropic-messages" className="bg-[#0e121d]">
                  Anthropic Messages
                </option>
              </select>
            </div>

            <div className="sm:col-span-7 space-y-1.5">
              <label className="text-xs font-medium text-slate-300">内网网关 Base URL</label>
              <div className="flex gap-2">
                <input
                  value={gatewayUrl}
                  onChange={(e) => setGatewayUrl(e.target.value)}
                  placeholder="https://ai-gw.company.internal/v1"
                  className="flex-1 min-w-0 px-3 py-2 rounded-xl bg-[#090c14] border border-white/10 text-xs font-mono text-white focus:outline-none focus:border-indigo-400"
                />
                <button
                  type="button"
                  onClick={handleTestGateway}
                  disabled={testing}
                  className="px-3 py-2 rounded-xl bg-cyan-500/15 hover:bg-cyan-500/25 border border-cyan-400/35 text-cyan-200 text-xs font-medium flex items-center gap-1.5 whitespace-nowrap shrink-0 cursor-pointer transition disabled:opacity-50"
                >
                  {testing ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <PlugZap className="w-3.5 h-3.5" />}
                  测试并拉取模型
                </button>
              </div>
            </div>
          </div>

          {/* Live Test Result & Clickable Model Picker */}
          {testResult && (
            <div
              className={`rounded-xl p-3 border text-xs space-y-2 ${
                testResult.ok
                  ? 'bg-emerald-500/[0.08] border-emerald-500/30 text-emerald-200'
                  : 'bg-rose-500/[0.08] border-rose-500/30 text-rose-200'
              }`}
            >
              <div className="flex items-center gap-2 font-medium">
                {testResult.ok ? (
                  <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0" />
                ) : (
                  <AlertTriangle className="w-4 h-4 text-rose-400 shrink-0" />
                )}
                <span>{testResult.message}</span>
              </div>
              {testResult.models.length > 0 && (
                <div className="flex flex-wrap gap-1.5 max-h-24 overflow-y-auto pt-1">
                  {testResult.models.map((m) => (
                    <button
                      key={m}
                      type="button"
                      onClick={() => setModelName(m)}
                      className={`px-2 py-0.5 rounded-md font-mono text-[11px] border transition cursor-pointer ${
                        modelName === m
                          ? 'bg-indigo-500 text-white border-indigo-400'
                          : 'bg-[#0b0f1a] text-slate-300 border-white/10 hover:border-indigo-400/50'
                      }`}
                    >
                      {m}
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* Model Name + Optional Write-only Server API Key */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5">
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-slate-300">模型名称</label>
              <input
                value={modelName}
                onChange={(e) => setModelName(e.target.value)}
                placeholder="例如：deepseek-flash"
                className="w-full px-3.5 py-2 rounded-xl bg-[#090c14] border border-white/10 text-xs font-mono text-white focus:outline-none focus:border-indigo-400"
              />
            </div>

            <div className="space-y-1.5">
              <label className="text-xs font-medium text-slate-300 flex items-center justify-between">
                <span className="flex items-center gap-1">
                  <KeyRound className="w-3 h-3 text-slate-400" />
                  更新服务端 API Key（可选）
                </span>
                <span className="text-[10px] text-emerald-400">
                  {config?.api_key_configured ? '服务端已托管' : '未配置'}
                </span>
              </label>
              <input
                type="password"
                autoComplete="off"
                value={apiKeyInput}
                onChange={(e) => setApiKeyInput(e.target.value)}
                placeholder="留空则沿用服务端已有密钥（绝不下发浏览器）"
                className="w-full px-3.5 py-2 rounded-xl bg-[#090c14] border border-white/10 text-xs font-mono text-white placeholder:text-slate-500 focus:outline-none focus:border-indigo-400"
              />
            </div>
          </div>

          {/* Generation Budget Parameters */}
          <div className="grid grid-cols-3 gap-3">
            <div className="space-y-1.5">
              <label className="text-[11px] font-medium text-slate-300">最大输出 Tokens</label>
              <input
                type="number"
                min={1024}
                max={1000000}
                value={maxTokens}
                onChange={(e) => setMaxTokens(Number(e.target.value))}
                className="w-full px-3 py-1.5 rounded-xl bg-[#090c14] border border-white/10 text-xs font-mono text-white focus:outline-none focus:border-indigo-400"
              />
            </div>
            <div className="space-y-1.5">
              <label className="text-[11px] font-medium text-slate-300">硬超时强杀 (秒)</label>
              <input
                type="number"
                min={15}
                max={3600}
                value={timeoutSeconds}
                onChange={(e) => setTimeoutSeconds(Number(e.target.value))}
                className="w-full px-3 py-1.5 rounded-xl bg-[#090c14] border border-white/10 text-xs font-mono text-white focus:outline-none focus:border-indigo-400"
              />
            </div>
            <div className="space-y-1.5">
              <label className="text-[11px] font-medium text-slate-300">采样温度 (可留空)</label>
              <input
                type="text"
                value={temperature}
                onChange={(e) => setTemperature(e.target.value)}
                placeholder="默认 0.4"
                className="w-full px-3 py-1.5 rounded-xl bg-[#090c14] border border-white/10 text-xs font-mono text-white focus:outline-none focus:border-indigo-400"
              />
            </div>
          </div>

          {/* supports_vision toggle */}
          <div className="rounded-xl p-4 bg-[#121625] border border-white/10 flex items-center justify-between gap-4">
            <div className="flex items-start gap-3">
              {supportsVision ? (
                <Eye className="w-5 h-5 text-emerald-400 shrink-0 mt-0.5" />
              ) : (
                <EyeOff className="w-5 h-5 text-amber-400 shrink-0 mt-0.5" />
              )}
              <div>
                <div className="text-xs font-medium text-white">
                  支持多模态视觉（supports_vision）
                </div>
                <p className="text-[11px] text-slate-400 mt-0.5 leading-relaxed">
                  {supportsVision
                    ? '已开启：允许在工作台导入共享图元，AI 将同时读取示意图与文字交互规范。'
                    : '纯文本模式：保存时将弹窗二次提醒，且工作台将自动禁用图片图元导入入口。'}
                </p>
              </div>
            </div>

            <button
              type="button"
              role="switch"
              aria-checked={supportsVision}
              onClick={() => setSupportsVision((v) => !v)}
              className={`w-11 h-6 rounded-full p-0.5 transition shrink-0 cursor-pointer ${
                supportsVision ? 'bg-emerald-500' : 'bg-slate-600'
              }`}
            >
              <div
                className={`w-5 h-5 rounded-full bg-white shadow transition-transform ${
                  supportsVision ? 'translate-x-5' : 'translate-x-0'
                }`}
              />
            </button>
          </div>

          {/* Server-side API Key Security Notice */}
          <div className="rounded-xl px-3.5 py-2.5 bg-emerald-500/[0.08] border border-emerald-500/25 flex items-center gap-2.5 text-xs text-emerald-200">
            <ShieldCheck className="w-4 h-4 text-emerald-400 shrink-0" />
            <span>
              模型网关密钥仅存放于后端内存/环境变量，绝不下发至前端浏览器，亦不写入导出文件。
            </span>
          </div>
          </div>

          <div className="px-6 py-3.5 border-t border-white/[0.08] bg-[#0b0e17] flex items-center justify-end gap-2.5 shrink-0">
            <button
              type="button"
              onClick={onClose}
              className="px-4 py-2 rounded-xl text-xs text-slate-300 hover:bg-white/[0.06] whitespace-nowrap cursor-pointer"
            >
              取消
            </button>
            <button
              type="submit"
              disabled={saving}
              className="px-5 py-2 rounded-xl bg-gradient-to-r from-indigo-500 to-violet-500 hover:brightness-110 text-white text-xs font-medium shadow-md shadow-indigo-500/20 whitespace-nowrap cursor-pointer"
            >
              {saving ? '保存中...' : '保存配置'}
            </button>
          </div>
        </form>

        {/* US-10 Mandatory Pop Confirmation Dialog for Pure-Text Model */}
        {showPlainTextPop && (
          <div className="absolute inset-0 z-10 bg-black/75 backdrop-blur-sm flex items-center justify-center p-6">
            <div className="w-full max-w-md rounded-2xl bg-[#151a2a] border border-amber-400/40 p-6 shadow-2xl space-y-4">
              <div className="flex items-start gap-3">
                <div className="w-10 h-10 rounded-xl bg-amber-500/15 border border-amber-400/35 flex items-center justify-center shrink-0">
                  <AlertTriangle className="w-5 h-5 text-amber-300" />
                </div>
                <div className="space-y-1.5">
                  <h3 className="text-sm font-semibold text-white">纯文本模型能力提醒</h3>
                  <p className="text-xs text-slate-300 leading-relaxed">
                    当前配置为纯文本大模型（<code className="font-mono text-amber-200">supports_vision = false</code>），将无法使用图元图片导入功能，工作台「导入图元」入口将同步置灰禁用。是否确认保存？
                  </p>
                </div>
              </div>
              <div className="flex items-center justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setShowPlainTextPop(false)}
                  className="px-4 py-2 rounded-xl text-xs text-slate-300 hover:bg-white/[0.06] whitespace-nowrap cursor-pointer"
                >
                  取消修改
                </button>
                <button
                  type="button"
                  onClick={performSave}
                  disabled={saving}
                  className="px-4 py-2 rounded-xl bg-amber-500 hover:bg-amber-400 text-slate-950 text-xs font-semibold whitespace-nowrap cursor-pointer"
                >
                  {saving ? '保存中...' : '确认保存为纯文本模式'}
                </button>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
