export interface LogicRuleItem {
  trigger: string | null
  detail: string
}

export function parseControlLogic(raw?: string): LogicRuleItem[] {
  return (raw ?? '').split('|').map(part => part.trim()).filter(Boolean).map(part => {
    const match = part.match(/^([^:：]{1,12})[:：]\s*(.+)$/s)
    return match ? { trigger: match[1].trim(), detail: match[2].trim() } : { trigger: null, detail: part }
  })
}

export interface RequirementRule {
  control: string
  trigger: string
  detail: string
}

export interface RequirementSection {
  title: string
  summary: string
  ids: number[]
}

function category(trigger: string) {
  if (/悬停|移入|移出|提示/.test(trigger)) return '悬停与提示'
  if (/校验|限制|必填|错误/.test(trigger)) return '输入校验与限制'
  if (/输入|回车|失焦|聚焦|选择/.test(trigger)) return '输入与选择'
  if (/联动|条件|禁用|启用|状态/.test(trigger)) return '状态与联动'
  return '控件操作'
}

function escapeText(value: string) {
  return value.replace(/\s+/g, ' ').trim().replace(/[\\|`*_\[\]<>&#~]/g, '\\$&')
}

export function requirementSections(rules: RequirementRule[]): RequirementSection[] {
  const groups = new Map<string, RequirementSection>()
  rules.forEach((rule, index) => {
    const title = category(rule.trigger)
    const group = groups.get(title) ?? { title, summary: '', ids: [] as number[] }
    group.ids.push(index + 1)
    groups.set(title, group)
  })
  return [...groups.values()]
}

export function renderRequirements(page: string, version: number, rules: RequirementRule[], sections = requirementSections(rules)) {
  if (!rules.length) return ''
  const lines = [`# ${escapeText(page)} · 交互需求文档`, '', `画布版本 V${version} · ${rules.length} 条交互规则`]
  sections.forEach((section, index) => {
    lines.push('', `## ${index + 1}. ${escapeText(section.title)}`, '')
    if (section.summary) lines.push(escapeText(section.summary), '')
    const rows = new Map<string, { controls: string[]; trigger: string; result: string }>()
    for (const id of section.ids) {
      const { control, trigger, detail } = rules[id - 1]
      const result = trigger === '悬停' && control === detail ? `显示“${detail}”提示。` : detail
      const key = JSON.stringify([trigger, result])
      const row = rows.get(key) ?? { controls: [] as string[], trigger, result }
      row.controls.push(control)
      rows.set(key, row)
    }
    lines.push('| 控件 | 操作与条件 | 界面反馈 |', '|---|---|---|')
    for (const row of rows.values()) {
      lines.push(`| ${escapeText(row.controls.join('、'))} | ${escapeText(row.trigger)} | ${escapeText(row.result)} |`)
    }
  })
  return lines.join('\n') + '\n'
}
