# 中文 SFS 适配实验评估

## 实验输入

- 输入：`磁共振自动方案加载_v4.html`
- 处理方式：完整单 HTML 快照；未修改原始文件
- 适配层：`.claude/skills/reverse-sfs-zh/`
- 输出：`reverse-sfs-zh-static-facts.json`

## 本轮新增能力

中文适配层在原有 Skill 之外增加了单 HTML 运行时事实提取字段：

|事实域|结果|证据|
|---|---:|---|
|动态 `data-action` 控件|23 个唯一 action|HTML 模板/源码扫描|
|动作名称|23 个|`data-action` 与事件委托|
|集中 state 对象|已识别|约第 884 行|
|统一 render 函数|已识别|约第 1342 行|
|持久化函数|已识别|约第 909 行|
|localStorage key|`mr-protocol-loader-v1`|约第 757、909 行|
|规则匹配函数|已识别|约第 978 行|
|嵌入式 reference data|已识别|`script#reference-data`|

## 与原始 Skill 的差异

原始 `reverse-prd` 与 `reverse-spec` 仍然适合提供：

- 通用文档生成思路；
- PRD 与政策规格的读者分工；
- 版本快照、错误目录和追溯矩阵结构；
- HTML/SVG 渲染工具。

但原始确定性提取器对本 Demo 产生了路由、组件、状态和流程漏报。中文适配层补充了此类单文件 Demo 最关键的事实：

1. `data-action` 与运行时动作名；
2. `state`、`render()` 和覆盖层状态证据；
3. `localStorage` 持久化键；
4. 模板生成控件的源码行号；
5. 单 HTML 快照的文件规模、哈希和嵌入资源标识。

## 当前仍未完成

- 尚未执行浏览器动态回放，因此不能证明每个 action 均可成功走通；
- 尚未解析 `actions` 对象内部每个 handler 的完整条件和副作用；
- 尚未将脱敏聊天摘要接入适配层；
- 尚未自动把 `static-facts.json` 渲染为最终案例 SFS；
- 当前结果仍是事实层实验产物，不是正式需求文档。

## 结论

中文适配层已经完成独立部署和一次实验运行。相较原始韩文 Skill，它能以中文字段输出更适合案例 SFS 的输入事实，但下一步仍应增加 handler 级静态分析、浏览器回放和统一 SFS 模板渲染，才能进入可审查的生成链路。
