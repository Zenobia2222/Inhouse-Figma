import type { ShellLayout, ShellTheme, TraceStyle } from './types'

export interface ShellThemeMeta {
  id: ShellTheme
  name: string
  shortName: string
  mode: 'light' | 'dark'
  reference: string
  description: string
  swatches: [string, string, string, string]
}

export interface ShellArchetypeMeta {
  id: ShellLayout
  name: string
  shortName: string
  reference: string
  defaultTheme: ShellTheme
  traceStyle: TraceStyle
  chatPosition: 'left' | 'right'
  showLeftRail: boolean
  layoutBadge: string
  highlights: string[]
  description: string
}

export const SHELL_ARCHETYPES: ShellArchetypeMeta[] = [
  {
    id: 'floating-figma',
    name: '方案 A · Figma UI3 浮岛画布',
    shortName: 'A · 浮岛画布',
    reference: 'Figma UI3 + Penpot',
    defaultTheme: 'figma-light',
    traceStyle: 'summary-pill',
    chatPosition: 'right',
    showLeftRail: true,
    layoutBadge: '无边画布 · 悬浮胶囊 · 折叠摘要',
    highlights: [
      '全屏无边点阵画布，顶部居中悬浮胶囊工具岛',
      '右侧圆角浮岛抽屉，呼吸感留白 + 柔影层次',
      '15+ 条 Trace 默认折叠为单行摘要药丸，对话气泡成主角',
    ],
    description: '把所有操作面板收拢为悬浮岛屿，最大化画布沉浸感并彻底消除右侧 Trace 堆叠压迫感',
  },
  {
    id: 'split-v0',
    name: '方案 B · v0 / Linear 左话右画',
    shortName: 'B · 左话右画',
    reference: 'Vercel v0 + Linear + Cursor',
    defaultTheme: 'geist-light',
    traceStyle: 'stepper',
    chatPosition: 'left',
    showLeftRail: false,
    layoutBadge: '左话右画 · 44px单顶栏 · 时间轴',
    highlights: [
      '砍掉左侧图标轨与双行工具栏，合并为 44px 超薄单行顶栏',
      '左对话 (36%) + 右画布 (64%)，符合“左提需求、右看结果”阅读流',
      'Trace 改为垂直细线时间轴（无嵌套方框），画布顶部像浏览器栏',
    ],
    description: '极简高屏效工程双栏布局，去掉一切多余边框与套娃卡片，极度清爽克制',
  },
  {
    id: 'clinical-console',
    name: '方案 C · Siemens iX 暗室控制台',
    shortName: 'C · 暗室控制台',
    reference: 'Siemens syngo / iX + GE Ethos',
    defaultTheme: 'clinical-dark',
    traceStyle: 'log-table',
    chatPosition: 'right',
    showLeftRail: true,
    layoutBadge: '直角密排 · 底部版本轨 · 仪器日志',
    highlights: [
      '0~3px 硬朗工业直角 + 1px 精密网格无缝拼接，暗室零眩光',
      '画布底部新增横向版本血缘轨（V1 → V2 → V3），一键横切盲评',
      'Trace 改为等宽仪器日志表格流，一屏扫完 20 步状态与耗时',
    ],
    description: '专为医疗影像暗室与高信息密度工程控制台打造，硬朗克制、一眼掌控全局',
  },
  {
    id: 'editorial-tabs',
    name: '方案 D · Carbon 暖灰 · 顶部版本标签',
    shortName: 'D · 标签工作台',
    reference: 'IBM Carbon g10 + Claude Artifacts',
    defaultTheme: 'carbon-warm',
    traceStyle: 'grouped',
    chatPosition: 'right',
    showLeftRail: false,
    layoutBadge: '顶部版本Tab · 暖灰纸感 · 文档流',
    highlights: [
      '画布上方直接呈现浏览器式横向版本标签页（V1 | V2 | V3）',
      '右侧采用无框文档流排版 + 浮动输入卡片，阅读长对话极舒适',
      '低蓝光暖灰纸感底色 + 深青绿点缀，长时间评审不刺眼',
    ],
    description: '像浏览器标签一样零阻力对比多个生成版本，兼顾文档阅读舒适度与评审效率',
  },
]

export const SHELL_THEMES: ShellThemeMeta[] = [
  {
    id: 'geist-light',
    name: 'Vercel Geist 极简白',
    shortName: 'Geist 白',
    mode: 'light',
    reference: 'Vercel Geist + shadcn/ui',
    description: '黑白高对比极简中性色',
    swatches: ['#f5f5f5', '#ffffff', '#fafafa', '#171717'],
  },
  {
    id: 'figma-light',
    name: 'Figma UI3 评审灰白',
    shortName: 'Figma 灰白',
    mode: 'light',
    reference: 'Figma UI3 + Penpot',
    description: '柔和冷灰画布 + 精准蓝',
    swatches: ['#e8eaee', '#ffffff', '#f5f6f8', '#0d99ff'],
  },
  {
    id: 'carbon-warm',
    name: 'Carbon 暖灰纸感',
    shortName: 'Carbon 暖灰',
    mode: 'light',
    reference: 'IBM Carbon g10 + Paper',
    description: '低蓝光暖灰 + 深青绿',
    swatches: ['#ebe8e1', '#f8f7f3', '#ffffff', '#0f766e'],
  },
  {
    id: 'clinical-dark',
    name: 'Siemens iX 暗室炭灰',
    shortName: '暗室炭灰',
    mode: 'dark',
    reference: 'Siemens iX + GE Ethos',
    description: '医疗暗室炭灰 + 临床青蓝',
    swatches: ['#0c0f13', '#13171e', '#1a202a', '#00a4e4'],
  },
  {
    id: 'linear-dark',
    name: 'Linear 石墨研发深灰',
    shortName: 'Linear 石墨',
    mode: 'dark',
    reference: 'Linear + Radix Slate',
    description: '石墨深灰层级 + 钢蓝',
    swatches: ['#0e0f12', '#16171b', '#1e2026', '#3b82f6'],
  },
]

export function getShellThemeMeta(id: ShellTheme): ShellThemeMeta {
  return SHELL_THEMES.find((t) => t.id === id) || SHELL_THEMES[0]
}

export function getShellArchetypeMeta(id: ShellLayout): ShellArchetypeMeta {
  return SHELL_ARCHETYPES.find((a) => a.id === id) || SHELL_ARCHETYPES[0]
}
