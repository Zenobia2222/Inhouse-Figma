# 智能交互需求管理平台 — Phase 3 Design Specification（Harness、高保真重建与画布可视化编辑）

> **版本与状态**：v1.0（2026-12-09 · 对应 `main` 提交 `6566235` / PR 9287 已落地实现）  
> **参考基线**：[04-Phase1-DesignSpec.md](./04-Phase1-DesignSpec.md)（Phase 1 底座） / [09-Phase2-DesignSpec.md](./09-Phase2-DesignSpec.md)（Phase 2.0/2.1 设计稿拆图元） / [10-架构与部署Handoff.md](./10-架构与部署Handoff.md)

---

## 一、Phase 3 目标与范围边界

### 1.1 一句话目标
在保持 **Phase 1 隔离生成底座** 与 **Phase 2 稳定拆图元算法** 不变的前提下，补齐三个高频提效能力：
1. **个人多模型 / 多网关与可调生成 Harness**：允许每位用户为「原型生成」和「设计稿拆图元」分别配置不同的模型、API Key 与网关地址，并按需调节 Claude Code 生成参数与测试连通性。
2. **画布可视化直接编辑与局部对象锚定迭代**：支持在右侧预览画布上直接点选/框选组件，进行拖拽位移、缩放、改字、调整顺序并保存为新版本 `Vn+1`，也可将选中组件作为上下文锚点带入对话，让 Agent 做精准局部修改。
3. **高保真 HTML 重建与静态验收增强**：在工作区注入原稿画布骨架（分辨率 + 背景色采样）与布局层级标注，补齐多文件全局作用域自动桥接与 `node --check` 内联 JS 语法校验，降低白屏与样式漂移概率。

### 1.2 与 Phase 2 拆图元的协作红线
- **拆图元核心算法严格保持 Phase 2 稳定实现**：`backend/app/deconstruct.py` 维持单轮绝对像素坐标拆解（Anthropic `/v1/messages` 协议），不在拆图元层引入标尺网格叠加或千分比二次纠偏；`DesignDeconstructModal.tsx` 仅新增单轮最多勾选 50 个图元的保护提示。
- **解耦模型配置**：拆图元与原型生成共享个人配置入口，但允许各自指定独立模型、独立 API Key 与独立网关（`dc_gateway_base_url`），未填写时自动回退到主模型与主 Key。

---

## 二、增量架构与模块清单

### 2.1 模块协作图

```mermaid
flowchart LR
    subgraph Frontend["前端增量 (frontend/src/)"]
        ApiKey["ApiKeyModal.tsx\n连接与模型 + 原型生成 Harness\n网关模型拉取与连通性测试"]
        Canvas["PreviewCanvas.tsx +\nvisualEditBridge.ts\n画布点选/框选/拖拽/改字"]
        Chat["ChatTracePane.tsx +\nApp.tsx\n画布目标对象 target_components 挂载"]
    end

    subgraph Backend["后端增量 (backend/app/)"]
        Harness["harness.py\nHarnessSettings 校验与合并"]
        Probe["llm_probe.py\n/v1/models 拉取 + 连通性 Ping"]
        VisEd["visual_editor.py\ninject_pf_ids + apply_visual_patches"]
        LogSetup["logging_setup.py\n进程级日志初始化"]
        Core["main.py / run_manager.py /\ncc_cli.py / storage.py / validator.py"]
    end

    ApiKey -->|PUT /api/user/api-key| Harness
    ApiKey -->|POST /api/user/models/probe| Probe
    Canvas -->|POST .../visual-patch| VisEd
    Canvas -->|target_components| Chat
    Chat -->|POST /api/projects/.../runs| Core
    Harness --> Core
    VisEd --> Core
    LogSetup --> Core
```

### 2.2 新增与核心改动文件

| 层级 | 文件 | 职责说明 |
| :--- | :--- | :--- |
| 后端新增 | `backend/app/harness.py` | 定义 `HarnessSettings` Pydantic 模型、`parse_harness` / `merge_harness` 与安全工具白名单校验 |
| 后端新增 | `backend/app/llm_probe.py` | 封装网关 `/v1/models` 列表查询与最小请求连通性测试（`list_gateway_models` / `ping_model`） |
| 后端新增 | `backend/app/visual_editor.py` | 为预览 HTML 确定性注入 `data-pf-id`；应用位置/尺寸/文案/排序补丁（`apply_visual_patches`） |
| 后端新增 | `backend/app/logging_setup.py` | 幂等配置 root logger 输出到 `stderr`，确保 `uvicorn` 下 `app.*` 日志可见 |
| 前端新增 | `frontend/src/utils/visualEditBridge.ts` | 注入到预览 iframe 的交互编辑脚本，通过 `postMessage` 与宿主通信 |
| 后端改造 | `models.py` / `database.py` / `config.py` / `schemas.py` / `main.py` | `user_settings` 扩展 6 列、自动补列迁移、新增模型探测与画布补丁接口 |
| 后端改造 | `run_manager.py` / `runners/cc_cli.py` / `storage.py` / `validator.py` | 透传 `HarnessSettings` 与 `target_components`、画布骨架采样、JS 全局桥接与 `node --check` |
| 前端改造 | `ApiKeyModal.tsx` / `PreviewCanvas.tsx` / `ChatTracePane.tsx` / `App.tsx` / `api.ts` / `types.ts` | 双标签配置弹窗、画布编辑工具条、目标组件标签展示与接口对接 |

---

## 三、核心功能规格与数据模型

### 3.1 个人多模型 / 多网关与可调 Harness

#### 1. 数据库增量（`user_settings` 表）
在既有 `user_settings` 表基础上新增 6 个可空字段（`database.py` 的 `init_db()` 已内置 SQLite `PRAGMA table_info` 与 PostgreSQL `ADD COLUMN IF NOT EXISTS` 幂等迁移，无需手工建表）：

| 列名 | 类型 | 说明 |
| :--- | :--- | :--- |
| `preferred_model` | `VARCHAR(120)` | 个人覆写的原型生成模型名（留空则回退 `LOCKED_MODEL_ID`） |
| `deconstruct_model` | `VARCHAR(120)` | 个人覆写的拆图元视觉模型名 |
| `gateway_base_url` | `VARCHAR(256)` | 个人覆写的主网关地址（留空则回退 `LLM_GATEWAY_BASE_URL`） |
| `deconstruct_api_key_encrypted` | `TEXT` | 拆图元独立 API Key 的 Fernet 密文（留空则回退主 Key） |
| `deconstruct_api_key_masked` | `VARCHAR(32)` | 拆图元独立 Key 脱敏掩码（仅用于前端展示） |
| `harness_json` | `TEXT` | 序列化后的个人 `HarnessSettings` JSON |

#### 2. 模型与凭证解析优先级
- **原型生成**：模型取 `user.preferred_model` → `LOCKED_MODEL_ID`；网关取 `user.gateway_base_url` → `LLM_GATEWAY_BASE_URL`；Key 取用户主 BYOK Key（非 `REQUIRE_BYOK` 时回退 `LLM_API_KEY`）。
- **设计稿拆图元（`_resolve_deconstruct`）**：
  - 模型：`user.deconstruct_model` → `DECONSTRUCT_MODEL_ID` → `user.preferred_model` → `LOCKED_MODEL_ID`；
  - Key：`user.deconstruct_api_key_encrypted` →（未设个人拆图元模型且命中默认拆图元模型时）`DECONSTRUCT_API_KEY` → 用户主 Key；
  - 网关：`harness.dc_gateway_base_url` → `user.gateway_base_url` → `LLM_GATEWAY_BASE_URL`。

#### 3. `HarnessSettings` 字段与约束（`backend/app/harness.py`）

| 字段 | 类型 / 范围 | 默认值 | 作用 |
| :--- | :--- | :--- | :--- |
| `gen_max_output_tokens` | `int` (`1024..128000`) | `32768` | 写入 `CLAUDE_CODE_MAX_OUTPUT_TOKENS` |
| `gen_timeout_seconds` | `int` (`30..7200`) | `RUN_TIMEOUT_SECONDS` (`600`) | 单轮子进程硬超时 |
| `gen_allowed_tools` | 白名单子集 | `Read,Write,Edit,Glob,Grep` | 仅允许 `Read,Write,Edit,MultiEdit,Glob,Grep,LS,TodoWrite`，硬禁 Bash/Web |
| `gen_file_layout` | `four_files \| single_file` | `four_files` | 4 文件拆写防截断，或单文件 `index.html` |
| `gen_early_stop` | `bool` | `true` | 开启后要求落盘即结束，防止循环微调超时 |
| `gen_thinking_tokens` | `int` (`0..64000`) | `0` | `> 0` 时写入 `MAX_THINKING_TOKENS` |
| `gen_small_model` | `str` (`<=120`) | `""` | 可选覆盖 Claude Code 后台小模型（非原生网关建议留空） |
| `gen_extra_prompt` | `str` (`<=4000`) | `""` | 追加到每轮生成提示词末段的个人自定义约束 |
| `dc_gateway_base_url` | `http(s)://...` (`<=256`) | `""` | 拆图元专用网关覆盖地址 |

#### 4. 接口契约
- **`GET /api/user/api-key` & `PUT /api/user/api-key`**：支持局部更新（`api_key`、`preferred_model`、`deconstruct_model`、`gateway_base_url`、`deconstruct_api_key`、`clear_deconstruct_key`、`harness`、`reset_harness`），返回脱敏状态、`effective_gateway_base_url`、`harness` 与 `harness_defaults`。
- **`POST /api/user/models/probe`**：
  - 请求体：`{ target: "generation" | "deconstruct", api_key?, gateway_base_url?, model?, protocol?: "auto" | "anthropic" | "openai" }`；
  - `model` 留空时拉取目标网关 `/v1/models` 列表；提供 `model` 时发最小文本请求测试连通性并返回 `{ ok, models, latency_ms, protocol, message }`。

---

### 3.2 画布可视化直接编辑与局部锚定迭代

#### 1. 稳定 DOM 锚点注入（`inject_pf_ids`）
预览版本 HTML 渲染前，后端对 `<body>` 内可编辑标签确定性注入 `data-pf-id="pf_el_N"`（正则拆分跳过 `<script>` 和 `<style>` 块，绝不破坏业务脚本与样式）。同时在生成提示词中要求 Agent 为独立业务组件标注 `data-pf-component="组件中文名"`，便于前端显示可读名称。

#### 2. 直接编辑落盘为新版本（`POST /api/projects/{project_id}/versions/{version_num}/visual-patch`）
用户在 `PreviewCanvas` 开启可视化编辑后，通过 `visualEditBridge.ts` 进行拖拽位移、缩放、双击改字或同级排序调整，提交补丁数组 `VisualPatchOp[]`：
- 支持字段：`pf_id`（必填）、`component_name`、`dx`（`-4000..4000`）、`dy`（`-4000..4000`）、`width`（`16..4096`）、`height`（`12..4096`）、`text`（`<=2000`）、`reorder_delta`（`-20..20`）；
- 单次最多提交 `100` 条操作；
- 后端 `apply_visual_patches` 在 HTML 内维护独立的样式覆写块并安全更新文本/节点顺序，生成不可变新版本 **`Vn+1`**（保留完整回滚能力）。

#### 3. 选中对象带入对话局部迭代（`target_components`）
用户在画布上点选或框选一个或多个组件后，可将 `SelectedCanvasTarget[]`（含 `pf_id`、`component_name`、`tag`、`width`、`height`、`x`、`y`、`text_preview`）挂载到 `ChatTracePane` 输入区，随 `POST /api/projects/{project_id}/runs` 传入 `run_manager.py` → `cc_cli.py`，生成定向提示词要求 Agent 先 `Read` 再仅修改选中目标，避免误改页面其他区域。

---

### 3.3 高保真 HTML 重建与静态验收增强

- **原稿骨架与层级标注（`storage.py`）**：挂载设计稿参考图与私有裁片时，在 `.context/manifest.json` 中补充 `canvas_skeleton`（原始分辨率 + 顶部/左上/中部/底部背景色采样）与布局分区/父容器归属标注（`_annotate_layout_hierarchy`），辅助 Agent 对齐背景渐变与嵌套层次。
- **防白屏与防截断规则（`cc_cli.py` + `validator.py`）**：
  - 提示词明确要求 `data.js` 显式挂载 `window.APP_DATA`，避免 ES6 顶层 `const` 导致跨文件读取 `undefined`；
  - 后端 `validator.py` 在内联打包多文件时自动执行 `_bridge_top_level_script_globals`，兜底将跨 `<script>` 引用到的顶层 `const/let` 安全桥接到 `window`；
  - 静态验收阶段若容器内存在 `node`，自动执行 `_check_inline_scripts_syntax`（`node --check`）拦截明显 JS 语法错误；
  - 基于已有单文件版本增量迭代时，引导 Agent 直接 `Read` + `Edit` 工作区 `index.html`，防止新建未引入的外部文件导致改动不生效。

---

### 3.4 进程级日志与新增环境变量

- 新增 `backend/app/logging_setup.py`，应用启动时调用 `setup_logging(settings.log_level)`，将 `app.*` 日志以统一格式输出到 `stderr`（带幂等标记，支持 `--reload`）。
- `backend/app/config.py` 新增 3 个可选环境变量：
  - `DECONSTRUCT_MODEL_ID`（默认空）：服务端默认拆图元视觉模型；
  - `DECONSTRUCT_API_KEY`（默认空）：服务端默认拆图元 API Key（配合 `DECONSTRUCT_MODEL_ID` 生效）；
  - `LOG_LEVEL`（默认 `INFO`）：后端应用日志级别。

---

## 四、回归验收清单

| 编号 | 验收项 | 预期结果 |
| :--- | :--- | :--- |
| **P3-01** | 设置页独立配置拆图元模型/Key/网关并点击「测试连通」 | 返回延迟与成功状态，不覆盖主生成模型与主 Key |
| **P3-02** | 调整「原型生成 Harness」（如 `gen_file_layout`、`gen_extra_prompt`）后保存并刷新 | 配置持久化落库，下一次 Run 实际生效；点击「恢复默认」可重置 |
| **P3-03** | 使用设计稿拆图元并进入 Demo 制作 | 框选严格贴合原图（Phase 2 行为），生成页面正确嵌入真实素材裁片且无 JS 语法白屏 |
| **P3-04** | 在预览画布拖拽/缩放/改字并保存 | 调用 `visual-patch` 生成新版本 `Vn+1`，刷新后改动保留且可回滚至 `Vn` |
| **P3-05** | 在预览画布选中组件并带入对话发起局部修改 | Agent 仅修改目标组件区域，未破坏页面其他模块 |
