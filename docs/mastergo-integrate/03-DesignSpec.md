# MasterGo 设计直连与极简直出 — DesignSpec（03-DesignSpec）

> **文档路径**：`docs/mastergo-integrate/03-DesignSpec.md`
>
> **前置基线**：`01-US.md`（v2.0）、`02-SFS.md`（v2.0）

## 一、原流程 vs 现流程

### 1.1 原流程（Before：PNG 截图推测 + 重 Harness）

```mermaid
flowchart LR
    U[用户导出并上传 PNG] --> D[VLM 视觉拆解<br/>deconstruct.py<br/>看图猜坐标/文案/扣图]
    D --> H[拼装长 Harness Prompt<br/>+ 自定义提示词]
    H --> CC[Claude Code CLI<br/>cc_cli 生成代码]
    CC --> V1[V1 原型入库]
    V1 --> V2[V2+ 对话迭代 / 定义模式<br/>Flow 联调 / 离线导出]

```

> **瓶颈**：上游靠 VLM 猜设计事实（高密度界面易漏字、错位、图标糊），下游靠重型 Prompt 约束生成，链路长且容错低。

### 1.2 现流程（After：MasterGo 直连 + Codex 极简直出，存量保留）

```mermaid
flowchart TB
    subgraph NEW["新增：MasterGo 直连链路（仅空白 screen 页）"]
        M1[用户粘贴 MasterGo 链接<br/>https / mastergo_mcp://] --> M2[链接解析 + 单画板护栏<br/>分区 ≤ 80]
        M2 --> M3[异步编译离线快照<br/>.context/mastergo/ + 本地 PNG/SVG<br/>10001 退避 · 10020 降级]
        M3 --> M4[摘要确认 + 补充交互指令]
        M4 --> M5[Codex 极简直出引擎<br/>冻结极简契约 + 原生 view_image 自检]
        M5 --> M6[工作区资产反向同步<br/>+ 离线质量门禁 preflight]
        M6 --> M7[V1 入库 & 快照置 CONSUMED<br/>清理 .context/mastergo/ 彻底脱钩]
    end

    subgraph OLD["保留：原有 PNG 链路（零回归）"]
        P1[用户上传 PNG] --> P2[VLM 视觉拆解<br/>deconstruct.py]
        P2 --> P3[按配置路由引擎<br/>codex_cli / cc_cli]
    end

    M7 --> NEXT[V2+ 对话迭代 / 定义模式<br/>Flow 联调 / 离线导出<br/>（断网、删 Token 均正常）]
    P3 --> NEXT

```

### 1.3 关键变化对比

| 环节 | 原流程（Before） | 现流程（After） | 
| ----- | ----- | ----- | 
| **设计事实来源** | PNG 截图 + VLM 看图推测 | MasterGo MCP 确定性提取（JSON + 本地 PNG/SVG），PNG 链路并行保留 | 
| **生成引擎与契约** | `cc_cli` + 可编辑长 Harness Prompt | 默认 `codex_cli` + 只读冻结极简契约 + `view_image` 自检（可配置切回 `cc_cli`） | 
| **资产与质量闭环** | 依赖拆解切图 | 白名单下载 + SVG 净化 + AI 拆分资产反向同步 + V1 离线门禁拦截 | 
| **下游运行依赖** | 本地项目产物 | V1 入库即清理 `.context/mastergo/`，MasterGo 彻底退出，V2+ 完全一致 | 

## 二、数据模型与目录布局

### 2.1 数据库增量（`models.py` / `database.py`）

* **新增表 `mastergo_bundles`**（`id` 前缀 `mgb_`）：

  * 归属与状态：`project_id`、`page_id`、`user_ldap`、`state`（`QUEUED | FETCHING | READY | CONSUMED | FAILED | CANCELLED | EXPIRED`）。

  * 画板元信息：`file_id`、`page_node_id`、`layer_id`、`frame_name`、`canvas_width`、`canvas_height`。

  * 资产与参考图：`reference_image_hash`、`reference_source`（`none | mcp_render | user_upload`）、`section_count`、`asset_count`、`asset_hashes_json`、`missing_fonts_json`、`manifest_digest`。

* **扩展表 `user_api_keys`**：新增 `mastergo_token_encrypted`、`mastergo_token_masked`（与既有 LLM Key 共用服务端加密工具，独立更新/清空）。

* **扩展表 `generation_runs`**：新增 `mastergo_bundle_id`（可空），用于 V1 绑定与失败 Retry 复用。

### 2.2 工作区与资产目录布局

* **项目私有资产**：`<project_dir>/crops/<sha256>.(png|svg)`（全版本共享，过期清理绝不误删已被版本引用的文件）。

* **V1 运行工作区**：

  * `workdir/.context/mastergo/index.json` + `sections/sec_XX.json`（只读设计事实，V2+ 自动清理）

  * `workdir/assets/<sha256>.(png|svg)`（运行前用 `shutil.copyfile` 物化，兼容 Linux NAS 权限；运行后反向同步新增/拆分文件回 `crops/`）

## 三、核心模块设计

### 3.1 MCP 网关客户端（`backend/app/mastergo_mcp.py`）

* **适配器固定版本**：`backend/mastergo-adapter/package.json` 锁定 `@mastergo/magic-mcp@0.2.26`，由后端通过 Node stdio 拉起，禁止暴露 `mcp__applyDesign` / `mcp__getD2c`。

* **链接解析（`parse_mastergo_url`）**：支持 `https://mastergo.com/file/<fileId>`（含 `layer_id` / `source_layer_id` / `page_id`）及 `mastergo_mcp://<fileId>?layer_id=...`；拒绝非法域名、`/goto/` 短链及缺少目标参数的链接。

* **限流退避（`MasterGoRateLimitError`）**：捕获错误码 `10001` 并解析 `retryAfter`，自动退避重试（最多 2 次，单次上限 120s）。

### 3.2 离线快照编译器（`backend/app/mastergo_pipeline.py`）

* **异步调度（`MasterGoImportManager`）**：单用户最多 1 个活跃任务、全局并发受 `mastergo_max_concurrent_imports`（默认 `2`）限制；支持取消并清理临时目录；服务重启时残留未完成任务标为 `FAILED (MASTERGO_SERVER_RESTART)`。

* **编译流水线**：

  1. 拉取 TOC 并校验节点类型与分区上限：**`MAX_MASTERGO_SECTIONS = 80`**，超限立即抛出 `MASTERGO_TOO_MANY_SECTIONS`；

  2. 逐分区拉取可见节点（过滤隐藏图层），提取几何/样式/全量文案/`rowTexts` 差异，缺失即失败；

  3. 白名单下载位图（含 SSRF/重定向/大小/解码校验）+ 提取并净化 SVG，按终态字节算 SHA256 存入 `crops/`；

  4. 可选拉取整画板参考图：遇 `10015`/`10020` 权限不足不阻断，降级 `reference_source = "none"`；

  5. 落盘 `index.json` + `sections/sec_XX.json`（`indent=1` 紧凑序列化），更新状态为 `READY`。

### 3.3 资产同步与上下文隔离（`backend/app/storage.py`）

* **物化复制**：统一使用 `shutil.copyfile` 替代 `shutil.copy2`，避免 Linux NAS 挂载卷 `chmod/utime` 报 `PermissionError`。

* **反向同步（`sync_workdir_assets_to_project_crops`）**：AI 执行完毕后扫描 `workdir/assets/`，将模型拆分/新建的合法图片与 SVG 同步回项目 `crops/`，保障预览与离线包零 404。

* **V2+ 清理（`clear_workdir_mastergo_context`）**：非 MasterGo V1 运行前清空 `workdir/.context/mastergo/`，确保历史设计事实不污染 V2+ 对话。

### 3.4 Codex 极简直出引擎与配置收口（`config.py` / `runners/codex_cli.py`）

* **配置收口与自动分流**：在 `Settings`（`config.py`）中维护 `protoforge_runner_engine: Literal["auto", "cc_cli", "codex_cli"] = Field(default="auto", validation_alias="PROTOFORGE_RUNNER_ENGINE")` 与 `codex_model_id: str = Field(default="uih-oa-6.3", validation_alias="CODEX_MODEL_ID")`。`run_manager.py` 在 `auto` 模式下仅对 `clean_mg_bundle_id` 非空路由至 `codex_cli`（模型优先复用 `user_setting.preferred_model`，未配置时回落 `settings.codex_model_id`），其余场景全量走 `cc_cli`；`cc_cli` / `codex_cli` 仍作为强制模式保留。

* **隔离运行（`CodexCLIRunner`）**：通过 `write_isolated_codex_config` 生成隔离配置并规范化网关 `/v1` 地址；启用原生 `view_image`，解析并透传 `tool_call` / `view_image` SSE 事件。

* **冻结极简契约（`CODEX_FROZEN_PROMPT_CONTRACT` + `_build_minimal_codex_prompt`）**：

  * 仅声明工作区 `.context/mastergo/` 与 `assets/` 路径、离线零外链红线及 `view_image` 核对指引；

  * **P1 护栏**：明确禁止在终端执行 `npm install`（浏览器/字体/CLI）及调用 `apply_patch`，要求直接用本地脚本或标准文件读写修改代码。

### 3.5 质量门禁与错误分类（`mastergo_preflight.py` / `run_manager.py`）

* **离线门禁（`run_mastergo_preflight`）**：HTML 解析校验无外链资产、无 `.context/` 路径、无缺失本地文件、无 `≥ 85%` 画板面积的整页死图、无明显占位符。

* **输入互斥**：`run_manager.py` 在 `mastergo_bundle_id` 非空时校验空白 `screen` 页准入，拒绝混传多参考图 / Flow 源页 / 局部拾取目标。

* **错误分类（P2 修复）**：`run_manager.py` 识别上游 `concurrency limit` / `rate limit` 报错，映射为「LLM 账号并发数已达上限，请关闭其他占用会话或稍后重试（上一版本已完好保留）」。

## 四、API 契约总表

| 方法与路径 | 用途 | 关键输入 / 输出 | 
| ----- | ----- | ----- | 
| `GET / PUT / DELETE /api/user/api-key` | 管理 LLM Key 与 MasterGo Token | 新增 `mastergo_token`、`clear_mastergo_token` / `mastergo_token_configured`、`mastergo_token_masked` | 
| `GET /api/config/runtime` | 获取运行期配置 | 返回真实 `engine_type`（来自 `settings.protoforge_runner_engine`）及运行参数 | 
| `POST /api/projects/{id}/mastergo/pages` | 解析链接 / 列出页面画板 | 入 `url`；出 `file_id`、`resolved_layer_id`、`layers[]` | 
| `POST /api/projects/{id}/mastergo/import` | 发起异步快照编译 | 入 `url`、`page_id`、`layer_id`、`optional_reference_image_hash`；出 `MasterGoBundleOut` | 
| `GET /api/projects/{id}/mastergo/bundles/{bid}` | 轮询快照编译进度与摘要 | 出 `state`、尺寸、分区/资产数、`reference_source`、`missing_fonts`、错误信息 | 
| `POST /api/projects/{id}/mastergo/bundles/{bid}/cancel` | 取消进行中的导入任务 | 中止后台任务并清理临时文件 | 
| `GET /api/pages/{page_id}/mastergo/latest-bundle` | 恢复空白页最新 `READY` 快照 | 供前端刷新/重启后自动回填绑定 | 
| `POST /api/pages/{page_id}/runs` | 发起 V1 生成 | 扩展 `mastergo_bundle_id`（互斥校验 + V1 成功后置 `CONSUMED`） | 

## 五、前端变更设计

| 组件文件 | 变更要点 | 
| ----- | ----- | 
| `PreviewCanvas.tsx` | 空白 `screen` 页中央引导区与「拆图元」并列展示单一「从 MasterGo 导入设计稿」入口（等宽三列布局）；空白 `flow` 页独立渲染 Flow 引导，不展示 MasterGo / 拆图元入口 |
| `MasterGoImportModal.tsx`（新增） | 链接输入（兼容 `https://` 与 `mastergo_mcp://`）、画板单选列表、异步进度（含已用时与网络抖动 3 次容错）与取消、摘要卡片（含参考图状态、降级原因与缺字体提示，不展示有效期）、绑定并预填聊天框 |
| `PromptConfigModal.tsx` | 读取 `engine_type`：仅强制 `codex_cli` 下展示只读冻结契约并隐藏「保存提示词」按钮；`auto` / `cc_cli` 下保持可编辑并在 `auto` 下提示 MasterGo V1 自动走 Codex 冻结契约 |
| `ApiKeyModal.tsx` | 顶部状态条拆为 `LLM Key` / `拆图元` / `MasterGo` 三胶囊；支持首次仅填 MasterGo Token 保存；支持 `focusSection="mastergo"` 滚动高亮；保存后不自动关闭弹窗 |
| `ChatTracePane.tsx` / `TraceCard.tsx` | 移除「本页设计稿池」右上角小「从 MasterGo 导入」入口；绑定态禁用互斥入口并显示说明条；渲染历史「MasterGo 快照」角标、Codex 工具调用轨迹及分类后的中文错误标题；修复耗时 `0s` 回落与 `success` 态误亮红标 |
| `App.tsx` / `api.ts` / `types.ts` | 画布视口按 `activePage?.id` 动态维护并持久化（应用/恢复 MasterGo 快照自动同步尺寸，兼容窄画板与 4K）；空白 `screen` 页入口透传至 `PreviewCanvas`、清空输入框不静默解绑快照、失败/超时/中止保留并恢复 `recoverableMasterGoBundle` |

## 六、合并前收口改动清单（Code Review 4 项修复）

以下 4 项作为本 DesignSpec 的必达收口改动，与文档一同提交至 `feat/phase5-mastergo-mcp` 后再合并 `main`：

| 级别 | 文件 | 改动内容 | 
| ----- | ----- | ----- | 
| **P0** | `backend/app/config.py`、`main.py`、`run_manager.py` | `Settings` 新增 `protoforge_runner_engine`（`validation_alias="PROTOFORGE_RUNNER_ENGINE"`），全链路替换 `os.getenv` | 
| **P1** | `backend/app/mastergo_pipeline.py` | 新增 `MAX_MASTERGO_SECTIONS = 80`，TOC 解析后超限立即抛 `MasterGoPipelineError("MASTERGO_TOO_MANY_SECTIONS", ...)` | 
| **P1** | `backend/app/runners/codex_cli.py` | 在 `CODEX_FROZEN_PROMPT_CONTRACT` 与 `_build_minimal_codex_prompt` 中明确禁止 `npm install` 与终端 `apply_patch` | 
| **P2** | `backend/app/run_manager.py` | 识别 `concurrency limit` / `rate limit` 报错，输出专属并发上限提示（不再归类为网关断连） | 
