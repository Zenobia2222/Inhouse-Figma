/**
 * Builds a per-state element key for a DOM node inside a same-origin preview document.
 * The key is stable within one state snapshot; it is never used to merge elements across states.
 */
export function elementKey(node: Element): string {
  const parts: string[] = []
  let cur: Element | null = node
  while (cur && cur.nodeType === 1 && cur.tagName !== 'HTML') {
    const parent: Element | null = cur.parentElement
    const tag = cur.tagName.toLowerCase()
    let index = 1
    if (parent) {
      const sameTag = Array.from(parent.children).filter((c) => c.tagName === cur!.tagName)
      index = sameTag.indexOf(cur) + 1
    }
    parts.unshift(`${tag}:nth-of-type(${index})`)
    cur = parent
  }
  const action = node.getAttribute('data-action') ?? ''
  return [parts.join(' > '), action].filter(Boolean).join(' | ')
}

export function elementLabel(node: Element): string {
  const text = (node.textContent ?? '').replace(/\s+/g, ' ').trim()
  return (
    node.getAttribute('aria-label') ||
    node.getAttribute('title') ||
    text.slice(0, 24) ||
    node.tagName.toLowerCase()
  )
}

const INTERACTIVE = 'button, input, select, textarea, a[href], [data-action]'

export function collectCandidates(doc: Document): Array<{ key: string; label: string; action: string }> {
  const seen = new Set<string>()
  const out: Array<{ key: string; label: string; action: string }> = []
  for (const node of Array.from(doc.querySelectorAll(INTERACTIVE))) {
    const key = elementKey(node)
    if (seen.has(key)) continue
    seen.add(key)
    out.push({
      key,
      label: elementLabel(node),
      action: node.getAttribute('data-action') ?? '',
    })
  }
  return out
}
