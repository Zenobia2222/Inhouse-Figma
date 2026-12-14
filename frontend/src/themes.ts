import type { ShellTheme } from './types'

export interface ShellThemeMeta {
  id: ShellTheme
  name: string
  mode: 'light' | 'dark'
  description: string
}

export const SHELL_THEMES: ShellThemeMeta[] = [
  {
    id: 'light',
    name: '浅色工作台',
    mode: 'light',
    description: '柔和冷灰画布 + 纯白面板 + 精准蓝强调',
  },
  {
    id: 'dark',
    name: '深色暗室',
    mode: 'dark',
    description: '石墨深灰层级 + 低眩光暗室对比',
  },
]

export function getShellThemeMeta(id: ShellTheme): ShellThemeMeta {
  return SHELL_THEMES.find((t) => t.id === id) || SHELL_THEMES[0]
}
