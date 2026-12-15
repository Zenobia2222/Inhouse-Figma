# SFS 合并冲突补充分析

2026-12-14 · `feat/SFS_unmerged`（`2dbf318`）合入 `origin/main`（`c7b7aa6`）

本篇补充[原始冲突分析](./codex-session-1214-conflicts_analysis.md)第三节第 2、3 点，第四节第 8 点和第五节隐藏问题 1–4。代码行号对应合并尚未完成时的工作区，解决冲突后可按类名或函数名定位。

**优先修复两个会让用户选择失效的问题。** 页面接口按表单读取前端发来的 JSON，可能把指定历史版本的请求当成最新版本处理。`schemas.py` 中同名模型的第二份定义又会拒绝组件来源，并丢弃组件和 Skill 参数。两处需要分别修复，单改弹窗无法解决。

本文记录代码检查、隔离实验和合并建议。实验没有启动完整应用、写入数据库或调用 Agent。建议合并版仅在内存中验证过模型，仓库仍处于合并中。

## 1. `task_kind` 决定执行器如何处理任务

原文第三节第 2、3 点涉及 `backend/app/runners/base.py:49` 和 `backend/app/runners/cc_cli.py:360`。复核双方提交后确认，**两个分支都有 `task_kind`**。`base.py` 中紧随其后的冲突涉及 `page_id` 和 `page_type`，可以保留 main 新增的页面字段。

原型生成和 SFS 生成共用 Claude Code CLI。调用方用 `AgentRunContext.task_kind` 告诉执行器要交付什么产物。

| 执行环节 | `prototype` | `sfs` |
|---|---|---|
| 上下文创建 | `run_manager.py:723` 使用默认值 | `sfs_manager.py:435` 显式传入 `task_kind="sfs"` |
| 提示词 | `_build_cc_prompt()` 追加原型文件组织、布局和编辑规则 | 直接使用 SFS 管理器根据 Skill、输入事实和补充指令构造的 `ctx.prompt` |
| 设计稿还原 | 按上下文判断是否启用 | 跳过设计稿还原判断 |
| 提前结束 | 按 `early_stop`、写入次数、页面类型和 `index.html` 状态判断 | 跳过原型提前结束条件，仍受任务超时限制 |
| 预期产物 | `index.html` 及相关源码 | `SFS-draft.md`，由 SFS 管理器检查内容和章节 |

以“为保存按钮编写功能说明”为例，页面 HTML 是分析材料。若调用方漏传 `task_kind="sfs"`，默认的原型模式会追加编写页面的指令。即使 Agent 成功生成了 HTML，`sfs_manager.py:439` 也会因找不到 `SFS-draft.md` 判定任务失败。

`page_id` 标识页面，`page_type` 区分普通页面与流程页面，`source` 表示 SFS 分析对象。对页面 B 的某个按钮生成文档时，可以同时使用 `page_id=页面B`、`page_type=screen`、`source=selection` 和 `task_kind=sfs`。

**合并建议**　保留 main 的两个 CLI 冲突块。它们已有 SFS 分支，还定义了后续插件选择逻辑使用的 `is_design_reconstruction`。同时保留 SFS 管理器显式指定任务类型的代码。

## 2. 第 8 点详解：生成弹窗如何确定分析对象

`frontend/src/components/SfsGeneratorModal.tsx` 有 15 个冲突块。HEAD 提供选中组件、组件列表和 Skill 切换，main 提供当前页面和页面级请求入口。两套能力需要贯穿弹窗打开、请求提交和结果展示三个阶段。

### 2.1 用一个历史版本案例检查数据归属

假设患者管理页面 B 的最新版本为 V8，用户回看 V3，选中“新增患者”按钮并选择 `zh`。V3 的按钮打开弹窗，V8 已改为跳转页面。若后台从 V8 补取 JS 处理函数，生成的文档就会描述错误的交互，即使按钮名称完全相同。

建议这次操作提交 `POST /api/pages/page-B/sfs-runs`，页面 ID 由路径提供，请求体保留画布版本、组件和生成风格。

```json
{
  "source": "selection",
  "version_num": 3,
  "targets": [
    {
      "pf_id": "btn-add-patient",
      "component_name": "新增患者",
      "data_action": "openPatientEditor"
    }
  ],
  "skill_override": "zh",
  "include_session": true,
  "instruction": "说明保存成功和校验失败时的界面行为"
}
```

后台应从页面 B 的 V3 读取完整 HTML，结合选中片段查找事件处理函数。启用会话时只纳入当前用户在页面 B 的相关记录。任务记录和响应都应保留页面 B 与 V3，便于事后核对。

### 2.2 五种来源的建议行为

| `source` | 弹窗如何选择输入 | 提交和校验要点 |
|---|---|---|
| `latest` | 工具栏普通入口默认选中 | 使用活动页面最新版本。页面版本为 0 时显示暂无版本 |
| `version` | 用户在当前页面版本列表中选择 | 提交指定版本，后端核对版本归属 |
| `selection` | 画布或聊天区通过 `initialTargets` 带入组件 | 至少一个组件，提交 `targets` 和实际预览版本。缺少版本时避免静默改用最新版本 |
| `html` | 本地单个 HTML | 用表单上传文件，保留 Skill 和补充指令 |
| `folder` | 本地目录快照 | 至少包含一个 HTML，保留相对路径和关联资源 |

### 2.3 弹窗状态与请求参数

1. **打开弹窗。** 同时保留 `activePage` 和 `initialTargets`。弹窗关闭时组件可能仍挂载，重新打开时应同步选中内容、来源和预览版本。切换页面后清理旧页面的组件与上传快照。
2. **显示版本。** 用 `activePage?.current_version ?? project?.current_version ?? 0` 统一初始化、重置、卡片文字和按钮禁用条件。`??` 会保留新页面的合法值 `0`，`||` 会错误回退到项目版本。
3. **切换来源。** 只给 `html` 和 `folder` 附带文件。`api.ts` 根据有无文件决定请求格式，残留的文件可能让一次组件请求意外走上传分支。
4. **选择 Skill。** 后端按本次 `skill_override`、个人 `sfs_skill`、系统默认值的顺序选择。HEAD 弹窗初始值为 `v12`，若每次都提交它，个人默认值就无法生效。建议提供“使用个人默认配置”，选中时省略覆盖参数。
5. **接收结果。** 有活动页面时调用 `createPageSfsRun`，旧项目入口保留 `createSfsRun`。拿到 `run.id` 后订阅任务事件，完成后显示草稿和警告。切页或重新打开弹窗时应避免旧任务结果覆盖新任务。

## 3. 隐藏问题 1：Pydantic 模型为什么会失效

### 3.1 请求、响应与数据库各自管什么

Pydantic 根据 Python 类型和字段约束校验数据，补默认值，并把模型转换成可返回给前端的数据。`schemas.py` 定义接口允许接收和返回的字段。`models.py` 中的 SQLAlchemy 模型负责数据库表与记录。数据库保存了 `page_id`，并不保证接口响应也会包含它。

在本项目中，`SfsRunCreate.model_validate()` 解析请求，`_serialize_sfs_run()` 构造 `SfsRunOut`。`SfsDonePayload` 描述任务结束事件。当前 SSE 发送逻辑直接构造 JSON，因此还需单独检查实际事件内容。

### 3.2 为什么 Git 没有标记冲突

双方的模型被自动合并到不同位置。Python 允许模块内重复定义同名类，第二次执行 `class` 时会把名称绑定到新类。应用加载完成后，`from app.schemas import SfsRunCreate` 取到第二份定义，第一份的字段不会自动继承过来。

| `backend/app/schemas.py` 中的模型 | 第一份 HEAD | 第二份 main | 建议合并方式 |
|---|---|---|---|
| `SfsRunCreate` | 第 383 行，五种来源、`targets`、`skill_override` | 第 420 行，四种来源，无组件和 Skill 字段 | 保留第一份，页面 ID 由 URL 提供 |
| `SfsRunOut` | 第 394 行，允许 `selection`，缺少 `page_id` | 第 427 行，有 `page_id`，拒绝 `selection` | 第一份加入 `page_id: Optional[str] = None` |
| `SfsDonePayload` | 第 412 行 | 第 446 行，字段相同 | 仅保留一份 |

### 3.3 同一次合并可能出现四种不同症状

| 用户看到的现象 | 发生位置 | 原因 |
|---|---|---|
| 选中按钮后不能创建任务 | 请求校验 | 第二份 `source` 的 `Literal` 没有 `selection`，触发 `literal_error` |
| 指定生成风格后没有生效 | 请求解析 | 对合法来源 `latest`，第二份模型默认忽略未声明的 `skill_override` 和 `targets` |
| 普通最新版本请求也报错 | `main.py:1624` 后的属性访问 | 如果保留 HEAD 的读取逻辑，`body.targets` 在第二份类中没有定义，访问时抛出 `AttributeError` |
| 后台可能已启动，前端却拿不到任务 ID | 响应构造 | 只修请求模型时，第二份 `SfsRunOut` 仍拒绝 `source="selection"`，创建任务后可能无法返回结果 |

只保留 HEAD 同样有遗漏。响应模型会忽略传入的 `page_id`，前端无法从任务响应判断页面归属。这个现象本身不代表数据库里的字段被删除。

### 3.4 隔离实验结果

使用 `backend/.venv` 中的 Pydantic `2.14.4`，分别加载两个提交、当前自动合并文件和内存中去重并补齐字段的模型。对相同输入得到以下结果。

| 验证项 | HEAD | main | 当前自动合并 | 内存建议版 |
|---|---|---|---|---|
| `latest` 请求保留组件和 Skill 参数 | 保留 | 忽略 | 忽略 | 保留 |
| `selection` 请求 | 通过 | 拒绝 | 拒绝 | 通过 |
| `latest` 响应包含传入的 `page_id` | 丢失 | 保留 | 保留 | 保留 |
| `selection` 响应 | 通过 | 拒绝 | 拒绝 | 通过且保留页面 ID |

建议版还通过了五种来源的枚举校验。省略 `targets` 得到空列表，省略 `skill_override` 得到 `None`。版本号 0、空 `pf_id` 和未知 Skill 均被拒绝。`selection` 必须至少提供一个组件的业务规则仍需在请求处理或管理器中检查。

## 4. 隐藏问题 2–4：请求格式和页面归属

### 4.1 页面接口可能悄悄采用默认值

`frontend/src/api.ts:186` 中的 `createPageSfsRun` 在没有文件时发送 JSON。`backend/app/main.py:2625` 中的 `create_page_sfs_run` 使用 `Form` 和 `File` 声明参数。复用该函数的请求参数签名，在隔离的 FastAPI 路由中回显参数，得到以下值。

| 字段 | 提交值 | JSON 解析结果 | 表单解析结果 |
|---|---|---|---|
| `source` | `version` | `latest` | `version` |
| `version_num` | `2` | `null` | `2` |
| `include_session` | `true` | `false` | `true` |
| `instruction` | 仅写保存按钮 | 空字符串 | 仅写保存按钮 |

两个回显请求均返回 HTTP 200。该实验只测参数解析，未执行鉴权、文件上传或真实任务创建。正式接口声明的创建成功状态为 HTTP 202。验收时还要核对任务实际使用的参数。

建议项目级和页面级接口共用解析逻辑，按 `Content-Type` 分别读取 JSON 和上传表单，再用同一份 `SfsRunCreate` 校验普通字段。文件内容单独传递，上传分支也要读取 `skill_override`。手动调用 `model_validate()` 时应显式处理校验异常并返回清晰的客户端错误。

### 4.2 `page_id` 需要传到最终读取位置

main 的 `start_run()` 接收了 `page_id`，但创建 `SfsRun` 时没有写入，调用 `_execute()` 时也没有传递。该函数读取页面 HTML 时引用了未定义的 `page_id`。合并时需一起检查以下位置。

| 位置 | 应满足的条件 |
|---|---|
| `main.py` 的 `_require_owned_page()` | 校验页面归属，从已验证的页面取得项目与页面 ID |
| `sfs_manager.py` 的 `start_run()` | 最新版本取自当前页面，历史版本与选中组件使用相应版本，任务记录保存 `page_id` |
| `_execute()` 与 `storage.py:371` | 普通版本和组件回查都传 `page_id`。页面文件缺失时，仅在确认旧版产物归属后回退项目目录 |
| `_session_summary()` | 在项目和用户条件之上按页面过滤，防止相邻页面的需求进入当前文档 |
| `_serialize_sfs_run()` 与 `SfsRunOut` | 返回实际的 `page_id`、`version_num` 和 `source` |

## 5. 合并后回归清单

以下为待执行的端到端检查。建议先准备两个都拥有 V1 的页面，放入不同按钮和聊天内容，以便直接发现跨页读取。

- [ ] 页面 A 与 B 分别生成 V1 文档，核对输入快照、会话摘要、任务记录和返回的页面 ID。
- [ ] 页面 B 最新为 V8，预览 V3 并选中按钮。确认补取的 HTML 和文档交互描述都来自 V3。
- [ ] 关闭弹窗并切换页面后重新打开，确认选中组件、上传文件、版本和旧任务结果没有沿用。
- [ ] 上传 HTML 和目录时分别指定 Skill，确认后端实际加载的 Skill。切回组件来源后确认请求不再附带文件。
- [ ] 用 JSON 提交历史版本、会话开关和补充指令，核对创建响应及后台收到的参数。空组件选择应返回明确错误。
- [ ] 新页面版本为 0 时，最新版本入口提示暂无版本，本地文件导入仍可用。
- [ ] SFS 任务最终返回 Markdown 草稿和完成事件，原型任务仍执行页面生成规则，设计稿和流程页面的执行策略保持有效。
