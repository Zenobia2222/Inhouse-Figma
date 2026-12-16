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
  pf_id?: string
  control: string
  trigger: string
  detail: string
}

export interface RequirementSection {
  title: string
  summary: string
  ids: number[]
}

function escapeText(value: string) {
  return value.replace(/\s+/g, ' ').trim().replace(/[\\|`*_\[\]<>&#~]/g, '\\$&')
}

export function requirementSections(rules: RequirementRule[]): RequirementSection[] {
  const groups = new Map<string, RequirementSection>()
  rules.forEach((rule, index) => {
    const key = rule.pf_id ?? rule.control
    const group = groups.get(key) ?? { title: rule.control, summary: '', ids: [] as number[] }
    group.ids.push(index + 1)
    groups.set(key, group)
  })
  return [...groups.values()]
}

export function renderRequirements(page: string, version: number, rules: RequirementRule[], sections: RequirementSection[] = []) {
  if (!rules.length) return ''
  const summaries = new Map(sections.map(section => [[...section.ids].sort((left, right) => left - right).join(','), section.summary]))
  const lines = [`# ${escapeText(page)} · 交互需求文档`, '', `画布版本 V${version} · ${rules.length} 条交互规则`]
  requirementSections(rules).forEach((section, index) => {
    lines.push('', `## ${index + 1}. ${escapeText(section.title)}`, '')
    const summary = summaries.get(section.ids.join(','))
    if (summary) lines.push(escapeText(summary), '')
    lines.push('| 操作与条件 | 交互响应 |', '|---|---|')
    for (const id of section.ids) {
      const { control, trigger, detail } = rules[id - 1]
      const result = trigger === '悬停' && control === detail ? `显示“${detail}”提示。` : detail
      lines.push(`| ${escapeText(trigger)} | ${escapeText(result)} |`)
    }
  })
  return lines.join('\n') + '\n'
}
