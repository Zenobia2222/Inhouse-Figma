/**
 * Reduces the v6 prototype's runtime `state` to the fields that decide which screen is visible.
 * Selection, scroll and other transient fields are excluded so that they do not create new states.
 * This mapping is specific to the 磁共振自动方案加载 v6 prototype and is not a general HTML contract.
 */
export interface V6ScreenInput {
  view: string
  modal: { type: string } | null
  editor: unknown | null
  manager: unknown | null
  menu: string | null
  historyOpen: boolean
  historyRecord: unknown | null
}

export function v6Signature(s: V6ScreenInput): string {
  return [
    `view=${s.view}`,
    `modal=${s.modal ? s.modal.type : '-'}`,
    `editor=${s.editor ? 1 : 0}`,
    `manager=${s.manager ? 1 : 0}`,
    `menu=${s.menu ?? '-'}`,
    `history=${s.historyOpen ? 1 : 0}`,
    `record=${s.historyRecord ? 1 : 0}`,
  ].join('|')
}
