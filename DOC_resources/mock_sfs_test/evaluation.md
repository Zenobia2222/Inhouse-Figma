# Mock SFS 实验评估

## 1. 实验范围

本次以 `磁共振自动方案加载_v4.html` 作为一个完整界面快照，分别运行：

- `.claude/skills/reverse-spec/scripts/extract.py`
- `.claude/skills/reverse-prd/scripts/extract.py`
- `flowgen.py`
- `render.py`

未运行需要模型/API 的生成阶段，也未运行 `claude-reverse-engineer` 的 Agent/Playwright 管线。因此本次结果是“确定性提取 + 人工源码核对”的 mock SFS，不是两个 Skill 的完整模型生成结果。

## 2. 产物

| 产物 | 说明 |
|---|---|
| `input-manifest.json` | 输入哈希、规模和覆盖率初始判断 |
| `reverse-spec/facts.md` | reverse-spec 确定性事实表 |
| `reverse-prd/facts.md` | reverse-prd 确定性事实表 |
| `reverse-spec/flow.json` | 原始流程骨架，空节点 |
| `reverse-prd/flow.json` | 原始流程骨架，空节点 |
| `flow-enriched.json` | 基于源码人工补充的 Demo 模块流程 |
| `flow-enriched.svg` | 由 Skill 的 flowgen 生成的流程图 |
| `SFS-mock.md` | 实验性 SFS 草稿 |
| `SFS-mock_20261210_024020.html` | 由 Skill 的 render.py 生成的 HTML 预览 |

## 3. 关键结果

### 3.1 两个 Skill 的一致性

两个 Skill 使用相同的确定性提取器，因此输出事实文件完全相同。它们的差异主要在后续文档目标：

- reverse-prd：目标是产品背景、目标、用户、User Story 和功能需求；
- reverse-spec：目标是规则、校验、状态、错误消息、权限和 QA。

在本单文件 Demo 上，二者没有体现出互补的提取能力差异。

### 3.2 对当前 Demo 的识别情况

提取器报告：路由 0、组件 0、API 0、状态 0、流程 0；同时报告 9 条规则和 185 条消息原材料。

人工核对源码后确认，Demo 实际包含：

- 4 类主要运行视图/状态：`blank`、`normal`、`auto`、`library`；
- 规则编辑器、协议管理器、历史扫描、队列、因素配置、Excel 导入等覆盖层；
- 集中的 `state` 对象和持久化 `data` 对象；
- 约 20 个以上可识别的 action 类型；
- localStorage 持久化；
- 规则匹配、年龄条件、规则保存校验、协议拖拽、Excel 解析等逻辑；
- 通过 `render()` 统一重绘页面和覆盖层。

因此，这次结果充分暴露了提取器的覆盖率问题：它“打开了文件并抽出一些字符串”，但没有恢复完整交互事实。

### 3.3 解析噪声

消息表中的部分记录不是最终用户文案，而是：

- JavaScript 模板片段；
- 函数体或表达式片段；
- 动态模板占位符；
- CSS 类名和内部 action 名称。

所以 `185` 不能直接解释为“185 条有效用户消息”。文案目录需要增加 HTML 文本节点、属性语义和模板表达式的分层过滤。

## 4. 对 SFS 方案的判断

本次实验支持原探讨稿中的架构结论：

> 整体快照、流程级分析、事实集中管理、章节级生成、整份统一渲染。

具体来说：

1. 完整 Demo 必须作为一个不可拆散的输入快照；
2. `HTML 文件` 是证据载体，不是业务分析单元；
3. “规则库配置”“患者自动加载”“正常扫描协议选择”“历史扫描”“Excel 导入”应作为流程/功能模块；
4. 静态事实和浏览器回放事实应合并，而不是只依赖一个正则提取器；
5. 逆向文档必须区分 Demo 已实现、生产能力、业务推断和待确认项。

## 5. Skill 可复用与不可直接复用部分

### 可复用

- 输入文件哈希和 As-Is 快照；
- 硬编码 Secret 扫描；
- 规则/消息/追溯矩阵的文档组织方式；
- `flowgen.py` 和 `render.py` 的确定性输出思路；
- reverse-prd 与 reverse-spec 的读者分工。

### 不应直接复用为正式事实层

- 当前 `routes/components/state/flow` 的统计；
- 当前消息目录的原始 185 条记录；
- 对内联模板的直接语义解释；
- 只依靠静态脚本生成完整 SFS 的假设。

## 6. 下一轮最小验证建议

在开发正式输入弹窗前，建议先做一个针对当前 Demo 的 P1 适配器，只输出结构化事实，不生成最终文档：

```text
static-facts.json
├── snapshot
├── views
├── overlays
├── controls
├── actions
├── state_fields
├── persistence
├── validation_rules
├── messages
├── embedded_reference_data
└── source_locations
```

最低验证项：

- 是否能将 `actions` 对象与 `data-action` 控件一一对应；
- 是否能从 `render()` 分支恢复视图和覆盖层；
- 是否能识别 `state` 字段的读写位置；
- 是否能识别 `commit()`、`localStorage` 和数据版本；
- 是否能从 `storeRule()`、`saveAutoField()`、`readExcel()` 提取校验事实；
- 是否能把动态模板中的最终文案与 JS 语法分开；
- 是否能生成稳定的源码行号证据。

动态回放应作为下一步单独实验，优先验证三条流程：

1. 患者选择 → 自动方案加载 → 开始检查；
2. 正常扫描 → 选择协议 → 保存规则；
3. 规则编辑 → Excel 导入 → 候选项更新。

## 7. 历史 SFS 样例的使用边界

`V11_5T_R3.2_SFS_数字助理.md` 适合提供：

- 版本记录和评审记录形式；
- 功能清单的粒度；
- 需求章节的组织方式；
- 需求、交互、资源和验收的表达参考。

不能直接复制到磁共振 Demo 的内容包括：

- 数字助理的业务目标；
- License 和产品入口规则；
- 多轮问答、原文检索、协议卡片等业务功能；
- 样例中的评审结论和发布限制。

## 8. 结论

本轮 mock 测试已经完成，源 HTML 未被修改，正式 US/SFS/DesignSpec 未被修改。两个已部署 Skill 可以作为文档生成和渲染参考，但对这类单文件、原生 JavaScript、动态模板 Demo，必须先增加面向“完整快照 + 运行时流程”的事实提取层。
