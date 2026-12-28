import React, { useEffect, useState } from 'react'
import { CheckCircle2, ClipboardList, FileText, Layers, Loader2, Lock, RotateCcw, Save, ShieldAlert, Sparkles, X } from 'lucide-react'
import { api } from '../api'
import { showLegacySfs } from '../documentFeatures'
import type { HarnessSettings, SfsSkillMeta, UserApiKeyStatus } from '../types'

const V0_DIRECT_PROMPT_STORAGE_KEY = 'protoforge_v0_direct_prompt_v1'

export const DEFAULT_V0_DIRECT_PROMPT =
  '请严格按照挂载的设计稿原图（以及已挂载的视觉图元，如有），1:1 高保真还原该界面：严格忠实原稿的全部中文与数字文案、分区布局比例、字号字重、间距圆角、配色与光影层次，严禁脑补或删减原稿内容；可操作的文字、图标和可选项用真实 button，表单用原生控件。保持初始画面，支持鼠标和键盘操作。由平台绑定按压反馈，勿写脚本、弹框或虚构跳转。'

export function loadV0DirectPrompt(): string {
  try {
    const saved = localStorage.getItem(V0_DIRECT_PROMPT_STORAGE_KEY)?.trim()
    return saved || DEFAULT_V0_DIRECT_PROMPT
  } catch {
    return DEFAULT_V0_DIRECT_PROMPT
  }
}

export function saveV0DirectPrompt(value: string): void {
  try {
    const trimmed = value.trim()
    if (!trimmed || trimmed === DEFAULT_V0_DIRECT_PROMPT.trim()) {
      localStorage.removeItem(V0_DIRECT_PROMPT_STORAGE_KEY)
    } else {
      localStorage.setItem(V0_DIRECT_PROMPT_STORAGE_KEY, trimmed)
    }
  } catch {
    // ignore storage errors in private mode
  }
}

type PromptTabId = 'gen' | 'v0' | 'dc' | 'sfs'

const FALLBACK_HARNESS: HarnessSettings = {
  gen_max_output_tokens: 100000,
  gen_timeout_seconds: 1800,
  gen_file_layout: 'four_files',
  gen_early_stop: true,
  gen_thinking_tokens: 0,
  gen_small_model: '',
  gen_allowed_tools: 'Read,Write,Edit,Glob,Grep',
  gen_extra_prompt: '',
  dc_gateway_base_url: '',
  dc_extra_prompt: '',
}

interface PromptConfigModalProps {
  open: boolean
  status: UserApiKeyStatus | null
  onClose: () => void
  onUpdated: (status: UserApiKeyStatus) => void
  onOpenByokModal: () => void
  onToast: (message: string, tone?: 'info' | 'success' | 'error') => void
}

export const PromptConfigModal: React.FC<PromptConfigModalProps> = ({
  open,
  status,
  onClose,
  onUpdated,
  onOpenByokModal,
  onToast,
}) => {
  const [tab, setTab] = useState<PromptTabId>('gen')
  const [genPrompt, setGenPrompt] = useState('')
  const [v0Prompt, setV0Prompt] = useState(DEFAULT_V0_DIRECT_PROMPT)
  const [dcPrompt, setDcPrompt] = useState('')
  const [sfsSkill, setSfsSkill] = useState<'v12' | 'zh'>('v12')
  const [sfsPrompt, setSfsPrompt] = useState('')
  const [skillContent, setSkillContent] = useState('')
  const [skillOriginal, setSkillOriginal] = useState('')
  const [skillMeta, setSkillMeta] = useState<SfsSkillMeta | null>(null)
  const [skillLoading, setSkillLoading] = useState(false)
  const [skillSaving, setSkillSaving] = useState(false)
  const [skillMsg, setSkillMsg] = useState('')
  const [skillError, setSkillError] = useState('')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [successMsg, setSuccessMsg] = useState('')

  const loadSkillBody = async (skillId: 'v12' | 'zh') => {
    setSkillLoading(true)
    setSkillError('')
    setSkillMsg('')
    try {
      const out = await api.getSfsSkill(skillId)
      setSkillMeta(out)
      setSkillContent(out.content)
      setSkillOriginal(out.content)
    } catch (err) {
      setSkillError(err instanceof Error ? err.message : 'Skill 内容加载失败')
      setSkillMeta(null)
      setSkillContent('')
      setSkillOriginal('')
    } finally {
      setSkillLoading(false)
    }
  }

  useEffect(() => {
    if (open) {
      setTab('gen')
      setGenPrompt(status?.harness?.gen_extra_prompt || status?.gen_default_rules_prompt || '')
      setV0Prompt(loadV0DirectPrompt())
      setDcPrompt(status?.harness?.dc_extra_prompt || status?.dc_default_guidance_prompt || '')
      setSfsSkill(status?.harness?.sfs_skill || 'v12')
      setSfsPrompt(status?.harness?.sfs_extra_prompt || '')
      setError('')
      setSuccessMsg('')
    }
    // Intentionally re-initialize drafts only when the modal opens,
    // avoiding overwriting in-progress user edits on background status refreshes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open])

  // Load the selected skill's body each time the SFS tab opens or the skill selection changes.
  useEffect(() => {
    if (open && tab === 'sfs') {
      void loadSkillBody(sfsSkill)
    }
  }, [open, tab, sfsSkill])

  useEffect(() => {
    if (!successMsg) return
    const timer = window.setTimeout(() => setSuccessMsg(''), 3000)
    return () => window.clearTimeout(timer)
  }, [successMsg])

  if (!open) return null

  const isCodexFrozenGen = status?.engine_type === 'codex_cli'
  const defaultGen = (status?.gen_default_rules_prompt || '').trim()
  const defaultDc = (status?.dc_default_guidance_prompt || '').trim()
  const savedPromptMessage = '全部提示词配置已保存并立即生效'

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault()
    setError('')
    setSuccessMsg('')

    // 1. Always persist V0 direct prompt locally
    saveV0DirectPrompt(v0Prompt)

    // 2. Normalize server-side prompts: send "" when unmodified so dynamic viewport/layout rules stay active
    const existingGen = (status?.harness?.gen_extra_prompt || '').trim()
    const normGen = isCodexFrozenGen
      ? existingGen
      : genPrompt.trim() === defaultGen
        ? ''
        : genPrompt.trim()
    const normDc = dcPrompt.trim() === defaultDc ? '' : dcPrompt.trim()
    const normSfs = sfsPrompt.trim()
    const serverChanged =
      (!isCodexFrozenGen && normGen !== existingGen) ||
      normDc !== (status?.harness?.dc_extra_prompt || '').trim() ||
      normSfs !== (status?.harness?.sfs_extra_prompt || '').trim() ||
      sfsSkill !== (status?.harness?.sfs_skill || 'v12')

    if (!status?.configured) {
      if (serverChanged) {
        setError('V0 一键还原提示词已保存到本地；保存「Demo 生成 / 拆图元」规则需先配置个人 API Key')
        return
      }
      setSuccessMsg('V0 一键还原提示词已保存到本地')
      onToast('V0 一键还原提示词已保存到本地', 'success')
      return
    }

    setSaving(true)
    try {
      const mergedHarness: HarnessSettings = {
        ...FALLBACK_HARNESS,
        ...(status.harness || {}),
        gen_extra_prompt: normGen,
        dc_extra_prompt: normDc,
        sfs_skill: sfsSkill,
        sfs_extra_prompt: normSfs,
      }
      const updated = await api.saveUserApiKey({ harness: mergedHarness })
      onUpdated(updated)
      setSuccessMsg(savedPromptMessage)
      onToast(savedPromptMessage, 'success')
    } catch (err) {
      setError(err instanceof Error ? err.message : '保存提示词失败，请重试')
    } finally {
      setSaving(false)
    }
  }

  const saveSkillBody = async () => {
    if (!skillMeta || skillSaving) return
    setSkillSaving(true)
    setSkillError('')
    setSkillMsg('')
    try {
      const out = await api.saveSfsSkill(skillMeta.skill_id, skillContent)
      setSkillMeta(out)
      setSkillContent(out.content)
      setSkillOriginal(out.content)
      setSkillMsg(`Skill「${out.name}」已保存，下一次 SFS 生成立即生效`)
    } catch (err) {
      setSkillError(err instanceof Error ? err.message : 'Skill 保存失败，请重试')
    } finally {
      setSkillSaving(false)
    }
  }

  const resetSkillBody = () => {
    setSkillContent(skillOriginal)
    setSkillError('')
    setSkillMsg('')
  }

  const resetCurrentTab = () => {
    setError('')
    setSuccessMsg('')
    if (tab === 'gen') {
      if (isCodexFrozenGen) return
      setGenPrompt(status?.gen_default_rules_prompt || '')
    } else if (tab === 'v0') {
      setV0Prompt(DEFAULT_V0_DIRECT_PROMPT)
    } else if (tab === 'sfs') {
      setSfsPrompt(status?.sfs_default_rules_prompt || '')
      setSfsSkill('v12')
      // Skill body edits are saved explicitly via saveSkillBody; no silent reset here.
    } else {
      setDcPrompt(status?.dc_default_guidance_prompt || '')
    }
  }

  const tabBtn = (id: PromptTabId, label: string, icon: React.ReactNode) => (
    <button
      type="button"
      onClick={() => {
        setTab(id)
        setError('')
        setSuccessMsg('')
      }}
      className={`px-3 py-1.5 rounded-lg text-xs flex items-center gap-1.5 cursor-pointer transition ${
        tab === id ? 'pf-seg-active font-medium' : 'pf-seg-idle'
      }`}
    >
      {icon}
      {label}
    </button>
  )

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 backdrop-blur-sm" style={{ backgroundColor: 'var(--pf-bg-overlay)' }}>
      <div className="pf-popover w-full max-w-3xl max-h-[88vh] flex flex-col overflow-hidden">
        {/* Header */}
        <div
          className="px-5 py-3.5 border-b flex items-center justify-between shrink-0"
          style={{ borderColor: 'var(--pf-border)' }}
        >
          <div className="flex items-center gap-2.5">
            <div className="w-8 h-8 rounded-lg flex items-center justify-center pf-btn-accent-soft">
              <FileText className="w-4 h-4" />
            </div>
            <div>
              <h3 className="text-sm font-semibold" style={{ color: 'var(--pf-text)' }}>
                提示词配置中心
              </h3>
              <p className="text-[11px]" style={{ color: 'var(--pf-text-muted)' }}>
                独立管理 Demo 生成规则、V0 一键还原与拆图元规则。固定安全规则由后端锁定。
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="pf-btn-ghost p-1.5 cursor-pointer"
            style={{ color: 'var(--pf-text-muted)' }}
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <form onSubmit={handleSave} className="flex flex-col flex-1 min-h-0">
          <div className="flex-1 overflow-y-auto px-5 py-4 space-y-4">
            {/* Tabs */}
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="pf-seg-track inline-flex p-0.5 rounded-lg">
                {tabBtn('gen', 'Demo 生成规则', <FileText className="w-3.5 h-3.5" />)}
                {tabBtn('v0', 'V0 一键还原', <Sparkles className="w-3.5 h-3.5" />)}
                {tabBtn('dc', '拆图元规则', <Layers className="w-3.5 h-3.5" />)}
                {showLegacySfs && tabBtn('sfs', 'SFS 生成规则', <ClipboardList className="w-3.5 h-3.5" />)}
              </div>
              {!(tab === 'gen' && isCodexFrozenGen) && (
                <button
                  type="button"
                  onClick={resetCurrentTab}
                  className="pf-btn px-2.5 py-1 text-[11px] flex items-center gap-1 cursor-pointer"
                >
                  <RotateCcw className="w-3 h-3" />
                  当前页恢复默认
                </button>
              )}
            </div>

            {tab === 'gen' && (
              isCodexFrozenGen ? (
                <section className="space-y-3">
                  <div
                    className="flex items-center gap-2 rounded-lg border px-3 py-2 text-xs font-medium"
                    style={{
                      backgroundColor: 'var(--pf-accent-soft)',
                      borderColor: 'var(--pf-accent-border)',
                      color: 'var(--pf-accent-text)',
                    }}
                  >
                    <Lock className="w-3.5 h-3.5 shrink-0" />
                    <span>当前引擎：Codex CLI（零 Harness 冻结提示词，系统锁定不可编辑）</span>
                  </div>
                  <pre
                    className="pf-input w-full px-3 py-2.5 text-[11px] leading-relaxed whitespace-pre-wrap font-mono select-text"
                    style={{ color: 'var(--pf-text-secondary)' }}
                  >
                    {status?.gen_contract_prompt || ''}
                  </pre>
                  <p className="text-[11px]" style={{ color: 'var(--pf-text-muted)' }}>
                    系统级规范由 Codex 引擎锁定；业务规则与交互偏好请直接在聊天输入框中说明。
                  </p>
                </section>
              ) : (
                <section className="space-y-3">
                  {status?.engine_type === 'auto' && (
                    <div
                      className="flex items-center gap-2 rounded-lg border px-3 py-2 text-xs"
                      style={{
                        backgroundColor: 'var(--pf-accent-soft)',
                        borderColor: 'var(--pf-accent-border)',
                        color: 'var(--pf-accent-text)',
                      }}
                    >
                      <Sparkles className="w-3.5 h-3.5 shrink-0" />
                      <span>MasterGo 导入生成 V1 将自动使用 Codex 极简冻结契约，后续 V2+ 与其他生成沿用下方规则。</span>
                    </div>
                  )}
                  <div className="space-y-1.5">
                    <label className="block text-xs font-medium" style={{ color: 'var(--pf-text-secondary)' }}>
                      Demo 视觉与编码规则提示词（可编辑；目标视口、单/多屏结构与收尾策略由系统动态注入，不会被此处覆盖）
                    </label>
                    <textarea
                      value={genPrompt}
                      onChange={(e) => setGenPrompt(e.target.value)}
                      rows={10}
                      maxLength={4000}
                      className="pf-input w-full px-3 py-2 text-xs leading-relaxed resize-y font-mono"
                    />
                  </div>
                  {status?.gen_contract_prompt && (
                    <details className="text-xs" open>
                      <summary
                        className="cursor-pointer select-none font-medium"
                        style={{ color: 'var(--pf-text-secondary)' }}
                      >
                        冻结契约段（安全与离线红线，不可编辑）
                      </summary>
                      <pre
                        className="pf-input mt-1.5 w-full px-3 py-2 text-[11px] leading-relaxed whitespace-pre-wrap font-mono"
                        style={{ color: 'var(--pf-text-secondary)' }}
                      >
                        {status.gen_contract_prompt}
                      </pre>
                    </details>
                  )}
                </section>
              )
            )}

            {tab === 'v0' && (
              <section className="space-y-3">
                <div className="space-y-1.5">
                  <label className="block text-xs font-medium" style={{ color: 'var(--pf-text-secondary)' }}>
                    V0 一键还原指令（从拆图元带入对话后自动预填，可修改后手动发送）
                  </label>
                  <textarea
                    value={v0Prompt}
                    onChange={(e) => setV0Prompt(e.target.value)}
                    rows={6}
                    maxLength={2000}
                    className="pf-input w-full px-3 py-2 text-xs leading-relaxed resize-y font-mono"
                  />
                  <p className="text-[11px] leading-relaxed" style={{ color: 'var(--pf-text-muted)' }}>
                    从拆图元弹窗点击「带入对话并进入demo制作」后，本指令会预填到对话框，用户可修改提示词和挂载对象，再手动发送生成；不会自动覆盖已有版本。
                  </p>
                </div>
              </section>
            )}

            {tab === 'dc' && (
              <section className="space-y-3">
                <div className="space-y-1.5">
                  <label className="block text-xs font-medium" style={{ color: 'var(--pf-text-secondary)' }}>
                    拆图元业务提示词（可编辑，完整替换默认描述与拆分粒度规则）
                  </label>
                  <textarea
                    value={dcPrompt}
                    onChange={(e) => setDcPrompt(e.target.value)}
                    rows={8}
                    maxLength={4000}
                    className="pf-input w-full px-3 py-2 text-xs leading-relaxed resize-y font-mono"
                  />
                </div>
                {status?.dc_contract_prompt && (
                  <details className="text-xs" open>
                    <summary
                      className="cursor-pointer select-none font-medium"
                      style={{ color: 'var(--pf-text-secondary)' }}
                    >
                      冻结契约段（安全隔离规则与 JSON 输出格式，不可编辑）
                    </summary>
                    <pre
                      className="pf-input mt-1.5 w-full px-3 py-2 text-[11px] leading-relaxed whitespace-pre-wrap font-mono"
                      style={{ color: 'var(--pf-text-secondary)' }}
                    >
                      {status.dc_contract_prompt}
                    </pre>
                  </details>
                )}
              </section>
            )}

            {tab === 'sfs' && (
              <section className="space-y-3">
                <div className="space-y-1.5">
                  <label className="block text-xs font-medium" style={{ color: 'var(--pf-text-secondary)' }}>
                    SFS Skill 风格（{sfsSkill === 'v12' ? '默认：业务澄清型 v12' : '当前：模板套填型 zh'}，决定文档骨架与措辞纪律）
                  </label>
                  <div className="grid grid-cols-2 gap-2">
                    {([
                      { id: 'v12' as const, label: '业务澄清型（v12 推荐）', detail: '需求概述→需求澄清→界面交互→工作流推演→中英文定义；源自真实 UIH 飞书 SFS 骨架' },
                      { id: 'zh' as const, label: '模板套填型（reverse-sfs-zh）', detail: '需求目标→功能描述→字段资源→界面设计；严格固定模板章节' },
                    ]).map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        onClick={() => setSfsSkill(opt.id)}
                        className={`text-left p-3 border transition cursor-pointer ${sfsSkill === opt.id ? 'pf-btn-accent-soft' : 'pf-card-interactive'}`}
                        style={{ borderRadius: 'var(--pf-radius-md)', borderColor: sfsSkill === opt.id ? 'var(--pf-accent-border)' : 'var(--pf-border)' }}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-xs font-medium" style={{ color: sfsSkill === opt.id ? 'var(--pf-accent-text)' : 'var(--pf-text)' }}>{opt.label}</span>
                          {sfsSkill === opt.id && <CheckCircle2 className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--pf-accent)' }} />}
                        </div>
                        <div className="text-[10px] mt-1 leading-relaxed" style={{ color: 'var(--pf-text-muted)' }}>{opt.detail}</div>
                      </button>
                    ))}
                  </div>
                </div>

                {/* Online SKILL.md body viewer/editor for the currently selected skill */}
                <div className="space-y-1.5">
                  <div className="flex items-center justify-between gap-2">
                    <label className="text-xs font-medium" style={{ color: 'var(--pf-text-secondary)' }}>
                      Skill 正文在线编辑（{skillMeta ? `《${skillMeta.name}》· ${(skillMeta.bytes / 1024).toFixed(1)} KB · 更新于 ${new Date(skillMeta.updated_at).toLocaleString()}` : '加载中…'}）
                    </label>
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        disabled={skillLoading || skillSaving || skillContent === skillOriginal}
                        onClick={resetSkillBody}
                        className="pf-btn px-2 py-1 text-[11px] flex items-center gap-1 cursor-pointer disabled:opacity-40"
                      >
                        <RotateCcw className="w-3 h-3" />
                        还原未保存修改
                      </button>
                      <button
                        type="button"
                        disabled={skillLoading || skillSaving || skillContent.trim() === skillOriginal.trim()}
                        onClick={saveSkillBody}
                        className="pf-btn-primary px-2.5 py-1 text-[11px] font-medium flex items-center gap-1 cursor-pointer disabled:opacity-40"
                      >
                        {skillSaving ? <Loader2 className="w-3 h-3 animate-spin" /> : <Save className="w-3 h-3" />}
                        保存 Skill
                      </button>
                    </div>
                  </div>
                  {skillError && (
                    <div className="text-[11px] p-2 rounded" style={{ color: 'var(--pf-danger-text)', backgroundColor: 'var(--pf-danger-bg)', border: '1px solid var(--pf-danger-border)' }}>{skillError}</div>
                  )}
                  {skillMsg && (
                    <div className="text-[11px] p-2 rounded" style={{ color: 'var(--pf-success-text)', backgroundColor: 'var(--pf-success-bg, rgba(34,197,94,0.08))', border: '1px solid rgba(34,197,94,0.35)' }}>{skillMsg}</div>
                  )}
                  {skillLoading ? (
                    <div className="h-48 flex items-center justify-center text-xs" style={{ color: 'var(--pf-text-muted)' }}>
                      <Loader2 className="w-4 h-4 animate-spin mr-2" /> 正在加载 Skill 内容…
                    </div>
                  ) : (
                    <textarea
                      value={skillContent}
                      onChange={(e) => setSkillContent(e.target.value)}
                      rows={16}
                      maxLength={190000}
                      spellCheck={false}
                      className="pf-input w-full px-3 py-2 text-[11px] leading-relaxed resize-y font-mono"
                      placeholder="Skill Markdown 正文（YAML front-matter 自动保留，不在编辑范围）"
                    />
                  )}
                  <p className="text-[10px] leading-relaxed" style={{ color: 'var(--pf-text-muted)' }}>
                    保存后仅对你的下一次及后续 SFS 生成生效。系统模板和其他用户的设置保持不变，YAML 头部原样保留。
                  </p>
                </div>

                <div className="space-y-1.5">
                  <label className="block text-xs font-medium" style={{ color: 'var(--pf-text-secondary)' }}>
                    SFS 业务补充规则（可选，追加在 Skill 之后；留空使用纯 Skill 默认）
                  </label>
                  <textarea
                    value={sfsPrompt}
                    onChange={(e) => setSfsPrompt(e.target.value)}
                    rows={6}
                    maxLength={4000}
                    placeholder="例如：所有交互行为必须写明触发条件与状态流转；按钮描述需包含置灰/禁用场景；禁止出现任何代码标识符。"
                    className="pf-input w-full px-3 py-2 text-xs leading-relaxed resize-y font-mono"
                  />
                </div>
                {status?.sfs_contract_prompt && (
                  <details className="text-xs">
                    <summary
                      className="cursor-pointer select-none font-medium"
                      style={{ color: 'var(--pf-text-secondary)' }}
                    >
                      冻结契约段（业务语义纪律与安全红线，不可编辑）
                    </summary>
                    <pre
                      className="pf-input mt-1.5 w-full px-3 py-2 text-[11px] leading-relaxed whitespace-pre-wrap font-mono"
                      style={{ color: 'var(--pf-text-secondary)' }}
                    >
                      {status.sfs_contract_prompt}
                    </pre>
                  </details>
                )}
              </section>
            )}

            {error && (
              <div className="pf-pill-danger rounded-lg px-3 py-2 text-xs flex items-center justify-between gap-2">
                <span className="flex items-center gap-1.5">
                  <ShieldAlert className="w-3.5 h-3.5 shrink-0" />
                  {error}
                </span>
                {!status?.configured && (
                  <button
                    type="button"
                    onClick={() => {
                      onClose()
                      onOpenByokModal()
                    }}
                    className="underline font-medium shrink-0 cursor-pointer"
                  >
                    去配置 API Key
                  </button>
                )}
              </div>
            )}
            {successMsg && (
              <div className="pf-pill-success rounded-lg px-3 py-2 text-xs flex items-center gap-1.5">
                <CheckCircle2 className="w-3.5 h-3.5 shrink-0" />
                {successMsg}
              </div>
            )}
          </div>

          {/* Footer */}
          <div
            className="px-5 py-3 border-t flex items-center justify-end gap-2 shrink-0"
            style={{ borderColor: 'var(--pf-border)', backgroundColor: 'var(--pf-bg-subtle)' }}
          >
            <button type="button" onClick={onClose} className="pf-btn px-3 py-1.5 text-xs cursor-pointer">
              关闭
            </button>
            {!(tab === 'gen' && isCodexFrozenGen) && (
              <button
                type="submit"
                disabled={saving}
                className="pf-btn-primary px-4 py-1.5 text-xs font-medium flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
              >
                <Save className="w-3.5 h-3.5" />
                {saving ? '保存中...' : '保存提示词'}
              </button>
            )}
          </div>
        </form>
      </div>
    </div>
  )
}
