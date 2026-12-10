---
name: reverse-sfs-zh
description: 将完整 HTML/React 原型快照和经过授权的会话摘要整理为中文案例格式 SFS 草稿的实验适配层。
argument-hint: <HTML文件或目录> --output <目录>
allowed-tools: Read, Glob, Write, Bash(find *), Bash(ls *), Bash(python */scripts/extract_html_facts.py *)
---

# reverse-sfs-zh — 中文 SFS 适配实验

本 Skill 是 `reverse-prd` 与 `reverse-spec` 的独立中文适配实验，不覆盖原始 Skill，也不把其输出直接视为正式 SFS。

## 输入边界

1. 将单个 HTML 或包含 HTML 与静态资源的目录作为一个整体快照。
2. 先记录相对路径、文件大小、SHA-256 和 HTML 数量。
3. 会话内容只能通过调用方提供的脱敏摘要进入；不得读取 `.context/sessions` 原始文件。
4. 原始文件只读，不在输入目录内写回。

## 分析顺序

1. 运行 `scripts/extract_html_facts.py` 生成 `static-facts.json`。
2. 核对 `data-action`、`actions`、`state`、`render()`、`localStorage`、模板函数和用户文案的源码位置。
3. 将事实区分为“Demo已实现”“Demo模拟”“上下文线索”“推断”“待确认”。
4. 按案例 SFS 的章节输出：版本记录、评审记录、需求目标、功能清单、功能描述、异常场景、数据埋点、字段资源、界面设计和边界事项。
5. 生成前必须保留输入清单与事实证据；不能用推断替换缺失证据。

## 交付物

```text
input-manifest.json
static-facts.json
SFS-draft.md
evaluation.md
```

## 语言与格式

- 正文默认使用简体中文；字段资源保留中英文两列。
- 功能交互使用“模块 | 元素 | 交互行为”表格。
- 正式生产能力、临床规则、权限、接口和埋点若无源码证据，必须标记“待确认”。
- 输出必须明确实验稿身份，不能伪装成已评审 SFS。
