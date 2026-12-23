# MasterGo 设计直连与极简直出 — 软件功能规格说明书（02-SFS）

> **文档路径**：`docs/mastergo-integrate/02-SFS.md`  
> **基线**：`docs/mastergo-integrate/01-US.md`（v2.0）

## F-01：个人 MasterGo 凭证管理（US-01）
* **配置入口**：复用 `/api/user/api-key`（`GET/PUT/DELETE`），支持独立保存、更新或清空 `mastergo_token`，不影响现有 LLM Key。
* **脱敏与隔离**：服务端对称加密落库，前端仅展示已配置状态与掩码；全链路（API/日志/SSE/Prompt/导出包）零明文输出；凭证、任务与快照按 `user_ldap + project_id` 双重隔离。
* **防注入**：MasterGo 返回的图层名、文案与描述一律按非可信数据处理，不可覆盖系统指令或工具权限。

## F-02：链接解析与单画板护栏（US-02）
* **准入**：仅空白普通页可用（`page_type == "screen" && current_version == 0 && baseline_version == 0`），前后端双重校验；同一用户仅允许 1 个活跃导入任务。
* **链接矩阵**：

| 链接形态 | 处理行为 |
| :--- | :--- |
| `https://mastergo.com/file/<id>?...&layer_id=...`（含 `source_layer_id`） | 直接定位目标画板导入 |
| `https://mastergo.com/file/<id>?page_id=...`（无 `layer_id`） | 拉取画板列表（名称 + 尺寸）供单选 |
| `mastergo_mcp://<id>?layer_id=...` | 直接解析并导入 |
| `/goto/` 短链、非法域名、缺定位参数、非画板节点 | 明确报错拒绝并提示修正 |

* **单画板护栏**：解析目录后校验分区数，超过 **`MAX_MASTERGO_SECTIONS = 80`** 立即中止并返回 `MASTERGO_TOO_MANY_SECTIONS`，提示用户改选单个具体画板（拦截多画板总览大容器）。

## F-03：异步快照编译与韧性机制（US-02）
* **状态机**：`QUEUED → FETCHING → READY → CONSUMED`；异常终态 `FAILED` / `CANCELLED` / `EXPIRED`。
* **交互与恢复**：后台异步编译，前端轮询进度并支持随时取消清理；页面刷新/服务重启后自动恢复空白页 `READY` 快照；V1 生成失败时快照保持 `READY` 可直接重试；过期清理仅回收未消费临时文件，绝不误删历史版本资产。
* **确定性提取**：过滤隐藏图层，提取逻辑尺寸、可见分区几何/样式、全量文案及 `rowTexts` 差异，产出不可变离线快照（`.context/mastergo/`）；关键分区缺失即失败。
* **限流与降级矩阵**：

| 异常场景 | 策略 |
| :--- | :--- |
| `10001` 频率限制 | 按 `retryAfter` 自动退避重试（最多 2 次、单次上限 120s），超限后失败提示 |
| `10015` / `10020`（无云端截图权限） | 不阻断，降级为 `reference_source = "none"`（纯结构化事实 + 本地资产）并在摘要提示 |
| Token 失效 / 无权限 | 立即失败并引导检查凭证或文件权限 |

## F-04：资产本地化与反向同步（US-02, US-03）
* **位图与 SVG**：位图仅允许白名单域名下载（含 SSRF/重定向/体积/解码校验）；SVG 经安全净化后按终态 SHA256 持久化至项目 `crops/`，运行前物化至工作区 `assets/`（仅复制内容，兼容 Linux NAS 权限限制）。
* **反向同步**：AI 生成完成后、V1 入库前，自动将工作区 `assets/` 中新增或拆分出的本地文件同步回项目资产区并纳入版本清单，杜绝预览 404。

## F-05：导入摘要确认与绑定准入（US-03）
* **确认触发**：`READY` 后展示摘要（画板名、尺寸、分区数、资产数、参考图状态、缺字体提示），自动绑定快照并预填基础提示词，由用户补充交互说明后手动发送。
* **互斥与优先级**：带 `mastergo_bundle_id` 生成 V1 时，拒绝混传多参考图、Flow 联调源页或局部拾取目标，并关闭共享图元匹配。冲突优先级：`平台安全与离线红线 > 用户明确指令 > MasterGo 设计事实 > 参考图 > AI 推断`。

## F-06：Codex 极简直出与双引擎透明化（US-03, US-05）
* **自动分流与强制模式**：后端通过 `Settings.protoforge_runner_engine` 读取 `PROTOFORGE_RUNNER_ENGINE`（默认 `auto`，亦支持 `cc_cli` / `codex_cli` 强制模式）。`auto` 模式下仅 MasterGo 导入生成 V1 自动路由到 `codex_cli`（模型取 `CODEX_MODEL_ID`，默认 `GPT-6.3-Astra`，不误传用户 Claude `preferred_model`），其余 PNG V1、V2+ 迭代、Flow 与 `redesign` 均走 `cc_cli`。经 `GET /api/config/runtime` 与 `GET /api/settings` 上报真实 `engine_type`。
* **Codex 契约**：使用冻结极简契约（`CODEX_FROZEN_PROMPT_CONTRACT`），直读 `.context/mastergo/` 与 `assets/`，启用内置 `view_image` 自检；**明令禁止**工作区执行 `npm install` 及调用 `apply_patch` 命令。
* **前端透明化**：`PromptConfigModal` 仅在强制 `codex_cli` 下全页只读锁定；`auto` 模式下保持可编辑并提示 MasterGo V1 自动走 Codex 冻结契约。`ChatTracePane` / `TraceCard` 实时展示 Codex 工具调用与 `view_image` 轨迹，总耗时零值自动回落 `finished_at - created_at`，且 `success` 态不被中间探测非零退出码误标红。

## F-07：质量门禁、错误分类与下游脱钩（US-03, US-04, US-05）
* **离线门禁（`run_mastergo_preflight`）**：V1 入库前拦截外链 URL、`.context/` 路径、缺失/不可读资产、单图覆盖 `≥ 85%` 整页死图及明显占位符。
* **错误分类**：识别上游 `Concurrency limit exceeded` / `rate limit`，返回「LLM 账号并发数已达上限，请关闭其他占用会话或稍后重试（上一版本已完好保留）」，不误报网关断连。
* **脱钩与零回归**：V1 提交后快照置 `CONSUMED`，不污染 V2+ 上下文；断网/删 Token 后 V2+ 编辑、定义模式、Flow 联调、Commit Message 与导出正常；既有 PNG 链路及 `cc_cli` 零退化。
