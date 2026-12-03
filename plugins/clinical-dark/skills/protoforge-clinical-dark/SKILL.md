---
name: protoforge-clinical-dark
description: 暗室医疗炭灰（GE Ethos / 西门子 syngo 风格）高保真医疗/工业专业界面规范
---

# 暗室医疗炭灰设计规范（Clinical Charcoal · 去 AI 味）

1. **色彩克制（严禁 AI 模板感）**：
   - 背景色 strictly 使用哑光炭灰层级：`#0e1116`（底板）、`#151a21`（面板）、`#1c232d`（悬浮/选中态）；
   - 边框 strictly 使用 1px 冷静细线 `#28313e`；
   - **严禁使用靛紫色、紫粉渐变、霓虹发光阴影、毛玻璃花哨装饰**；
   - 语义强调色仅限临床功能色：主操作冷青 `#0ea5e9`、正常/就绪 `#10b981`、警告/SAR `#f59e0b`、紧急/急停 `#ef4444`。
2. **精密排版与数值**：
   - 所有测量数值、层厚、TR/TE、时间、百分比必须使用等宽数字 `font-variant-numeric: tabular-nums`；
   - 信息密度高、留白克制、面板对齐严格（Grid 网格对齐，无多余圆角，圆角统一 `4px~6px`）。
3. **影像与复杂视图**：
   - 医疗影像（MRI/CT 定位像、断层图、定位框、标尺、窗宽窗位 WW/WL）优先使用 `<canvas>` 2D 程序化灰度渲染并支持交互调节，避免冗长手写 SVG。
4. **模块化输出**：
   - 拆分为 `styles.css`、`data.js`、`app.js`、`index.html` 四个精炼文件，零外链依赖。
