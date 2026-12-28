# ProtoForge 统一 Codex Harness 实施 Milestone 与验收标准

> **配套 RFC**：[`CODEX_HARNESS_PROPOSAL.md`](./CODEX_HARNESS_PROPOSAL.md)（起因、问题、架构边界、收益与 R1–R22 风险矩阵）  
> **工程规范**：[`AGENTS.md`](../AGENTS.md) · [`CODING_STANDARDS.md`](./CODING_STANDARDS.md)  
> **实施基线**：`e278197`（`main`）  
> **协作模式**：Gemini（Neon · 架构规格、前端/文档/部署、Diff 审查与 Git 集成）× Codex（GPT-6.3 Astra · 独立 Worktree 后端实现与回归测试）

---

## 1. 整体 Milestone 拓扑与排期总览

```mermaid
flowchart LR
    C11["C1.1\napp/harness 底座\n+ Codex Adapter"]
    C12["C1.2\nLangfuse v3 SDK\n+ 自部署 Compose"]
    C21["C2.1\n剥离旧 Runner\n业务契约与视觉能力"]
    C22["C2.2\nRunManager & RSI\n切单 Codex + 完整回滚"]
    C23["C2.3\nSFS & 轻量直调链\n切单 Codex + 遥测"]
    C24["C2.4\n前端配置迁移 + 镜像\n+ 删除旧 Runner"]
    C31["C3.1\n拆图元确定性管线\n+ Codex 工具自检"]
    C32["C3.2\nDeconstructJob 表\n+ 异步 SSE + Nginx"]
    C33["C3.3\n前端异步 Hook\n+ 防覆盖进度 UI"]
    C41["C4.1\nLangfuse Dataset\n+ 终审收官验收"]

    C11 --> C12 --> C21 --> C22 --> C23 --> C24 --> C31 --> C32 --> C33 --> C41
```

| Milestone | 子任务 | 主责 | 核心目标 | 风险等级 |
| --- | --- | --- | --- | --- |
| **C1：底座与遥测** | **C1.1** | Astra | 建 4 文件 `app/harness/` 包；实现 `codex_adapter` 修复 G02/G04/G07/G08/G10；建脱敏 JSONL fixtures 与单测 | 低 |
| | **C1.2** | Astra + Neon | 锁定 Langfuse v3 Python SDK + 导出 `requirements.txt`；实现有限队列 fail-open `telemetry.py`；提供独立 `deploy/docker-compose.langfuse.yml` | 低 |
| **C2：全面切单 Codex** | **C2.1** | Astra | 从 `cc_cli`/`static_batch`/`deconstruct` 剥离 9 类业务 Prompt 契约（含 Flow 隔离）、确定性视觉几何分析、公共直调协议函数，解除 `engine_type` 业务绑定（G01/G05/G06） | 中 |
| | **C2.2** | Astra | `run_manager.py`（创建/迭代/回退/Redesign/MasterGo/Flow/V0 RSI）切入 `codex_adapter`；升级完整候选快照回滚（G03）；挂接 Langfuse 轮次与终态 Score | 中高 |
| | **C2.3** | Astra | `sfs_manager.py`（`v12`/`zh`/`selection` + Skill 规范化 + 提取超时）与 6 处轻量直调 API 统一协议与 Langfuse 遥测 | 中 |
| | **C2.4** | Neon + Astra | 前端 `ApiKeyModal`/`PromptConfigModal` 迁至 `effective_settings/capabilities`（消除旧模型回写）；更新 `Dockerfile`（`@openai/codex`+Chromium+字体）与 `docker-compose.prod.yml`；迁完 16–20 组测试并彻底删除旧 Runner | 中高 |
| **C3：拆图元 Agent 化** | **C3.1** | Astra | 剥离并单测确定性拆图元管线（单一 `coordinate_space`、`catalog_rank` 接触表、7 步后处理、后校验）；实现 Codex 裁切脚本 + `view_image` 自检 | 中 |
| | **C3.2** | Astra | 新增轻量 `DeconstructJob` 表、`deconstruct_manager.py`、4 个异步端点 + SSE（0 空闲 DB 连接）、保留 `/extract` 同步兼容；更新 `deploy/nginx.conf` 覆盖全部 SSE 端点 | 中 |
| | **C3.3** | Neon | 前端抽离 `useDeconstructJob()` + `mapExtractResultToNodes()`，接入流式进度卡片与 6 重防迟到/防覆盖手工画框守卫 | 中 |
| **C4：评测与收官** | **C4.1** | Astra + Neon | 构建 11 类脱敏 Langfuse Golden Dataset 与不可变输入快照；跑完跨提交路由契约、生产镜像 10 项端到端验收与独立终审 `PASS` | 低 |

---

## 2. 跨里程碑全局硬门禁（每个子任务合入必过）

任何子任务合入 `main` 前，均须满足以下 6 条铁律：

1. **隔离环境复现**：后端在独立 Worktree `.venv` 下执行 `uv lock --check`、`uv sync --locked --python 3.12`、`uv export ... | diff -u requirements.txt -` 全零差异；前端（涉及前端变更时）执行 `npm ci`、`npm run typecheck`、`npm run lint`、`npm test`、`npm run build` 全过。
2. **静态与风格门禁**：`ruff check app tests scripts` 0 errors；`app/main.py`、`app/routers`、`app/services`、`app/harness` 通过 `ruff check --select I,D100`；`app/services` 与 `app/harness` 通过 `ruff check --select B`。
3. **跨提交路由契约校验**：改造前 `--dump` 基线，改造后通过 `ROUTE_CONTRACT_BASELINE=/tmp/... ./scripts/check.sh --backend` 严格比对；C1–C2 期间保持 **140 条路由 0 重复、OpenAPI 零意外变更**；C3.2 仅允许净增 4 条 `/deconstruct/jobs*` 路由且保留 `/deconstruct/extract` 兼容。
4. **核心硬不变量零违背**：严格遵守 [`AGENTS.md`](../AGENTS.md) 全部 13 条硬约定（`project_rw_lock.shared()` → `page_version_write_lock` 锁序、`version_write()` 唯一写入、软删除语义、SSE 0 空闲 DB 连接、前端 `pageSession` + `mergeProjectPageUpdate`、单 Worker）。
5. **安全边界硬校验**：子进程 `env` 严格白名单验证（断言 `DATABASE_URL`、`JWT_SECRET`、`KEY_ENCRYPTION_SECRET`、`AUTH_LDAP_BIND_PASSWORD`、`LANGFUSE_SECRET_KEY` 绝不出现在子进程环境中）。
6. **Git 集成纪律**：Astra 仅保留未提交现场并汇报全部变更与实测原始输出；Gemini 逐行 Diff 审查并独立复跑门禁后统一提交。

---

## 3. 分阶段详细规格与验收标准（C1.1 – C4.1）

### Milestone C1：极薄 Harness 底座、Codex Adapter 与 Langfuse v3

#### C1.1：`app/harness/` 底座与生产级 `codex_adapter.py`
- **主责**：Astra（独立 Worktree）
- **改动范围**：
  - 将 `backend/app/harness.py` 升级为 `backend/app/harness/` 包：
    - `__init__.py`（100% 向后兼容原 `app.harness` 全部公开符号）
    - `settings.py`（承接 `HarnessSettings`、`parse_harness`、`merge_harness`、`clean_gateway_url`、`resolve_deconstruct`，新增 `effective_settings` / `capabilities` 结构）
    - `profiles.py`（定义 `TaskKind`、`ModelProfile`、`TaskProfile`、模板指纹 `content_hash`、Prefix-Cache 分段协议 `stable_prefix + dynamic_suffix`）
    - `codex_adapter.py`（定义 `TaskSpec`、`Attachment`、`StreamEvent`、`UsageStats`、`FailureCategory`、`RunResult`、`CodexAdapter`）
  - 新增 `backend/tests/fixtures/codex_jsonl/`（脱敏 JSONL fixtures：成功含 usage、失败 `turn.failed`、重试、取消、超时、无终态退出、大行输出）与 `backend/tests/test_codex_adapter.py`。
- **必须修复的 Grill P0 项**：
  - 统一消费 `TaskSpec.prompt`（不再忽略 `prompt_override`，解决 G02）；
  - `exec` 与 `exec resume` **均透传 `-i <attachment>`**，且 `session_policy` 彻底解耦 `baseline_version`（解决 G04）；
  - 页面级持久会话用隔离页面目录 `CODEX_HOME`，无状态任务用临时目录，原子写 `config.toml`；校验会话归属，自动忽略历史 Claude UUID（解决 G07）；
  - 实施**最小白名单环境变量**与受控 `sandbox_mode = "workspace-write"`（禁止自动回退危险模式，解决 G08）；
  - 将 `stdin.write`/`drain()` 纳入进程组清理 `try` 块，显式校验终态 `turn.completed` 而非仅看 `rc == 0`，可选解析 `usage` 并保留脱敏原始字典（解决 G10）。
- **明确不动**：暂不修改 `run_manager.py`、`sfs_manager.py`、`routers/` 与前端，保持现有运行路径 100% 不变。
- **硬性验收标准**：
  - [ ] `python -c "from app.harness import HarnessSettings, parse_harness, merge_harness, resolve_deconstruct, SAFE_CC_TOOLS"` 退出码 0；
  - [ ] `test_codex_adapter.py` 全绿，实测覆盖：① `resume` 模式下新参考图确实进入子进程 `argv`；② `prompt_override` 确实进入 `stdin`；③ 同用户 2 并发任务 `config.toml` 路径隔离零竞争；④ 敏感环境变量 0 泄漏；⑤ `turn.failed` / 无终态退出 / 超时 / 取消均产出正确 `FailureCategory` 且无残留子进程；⑥ `usage` 缺失时记 `None/unknown` 而非 0；
  - [ ] `./scripts/check.sh --backend` 全绿，140 条路由契约零差异。

#### C1.2：Langfuse v3 依赖集成、`telemetry.py` 与自部署 Compose 栈
- **主责**：Astra（Python SDK 与 `telemetry.py`）+ Neon（`deploy/docker-compose.langfuse.yml` 与运维文档）
- **改动范围**：
  - `backend/pyproject.toml` + `backend/uv.lock` + 自动导出 `backend/requirements.txt`（锁版本引入 Langfuse v3 SDK，核验与 `httpx`、`pydantic`、`opentelemetry-api`、`protobuf` 零冲突）；
  - `backend/app/config.py` 新增可选 Langfuse 配置项（`langfuse_enabled`、`langfuse_host`、`langfuse_public_key`、`langfuse_secret_key`、`langfuse_queue_maxsize`、`langfuse_flush_timeout_seconds`）；
  - `backend/app/harness/telemetry.py`（单例初始化 + 有限容量队列 `put_nowait` + 后台消费任务 + shutdown 限时 flush + 确定性 `run_id → OTel Trace ID` 映射 + 脱敏过滤器严禁上报源码/截图/API Key/Cookie + fail-open 限频告警 + 未配置时零开销 no-op）；
  - `backend/app/main.py` lifespan 挂接 `telemetry.startup()` / `telemetry.shutdown()`；
  - `backend/tests/test_harness_telemetry.py`（测试未配置 no-op、Langfuse 不可达故障注入零阻塞、队列满安全丢弃计次、敏感字段脱敏、确定性 Trace ID 映射、Observation 与 Score 挂载）；
  - `deploy/docker-compose.langfuse.yml` + `deploy/.env.langfuse.example`（完整 6 服务独立栈：`langfuse-web`、`langfuse-worker`、独立 `postgres`、`clickhouse`、`redis`、`minio`，含资源限制、健康检查与独立卷，不与业务 Compose 强绑定）。
- **硬性验收标准**：
  - [ ] `uv lock --check`、`uv sync --locked --python 3.12`、`uv export | diff -u requirements.txt -` 全通过；
  - [ ] `test_harness_telemetry.py` 全绿（含 Langfuse 端口不可达时 100 次并发事件上报总耗时 `< 50ms`、内存/队列有界）；
  - [ ] `docker compose -f deploy/docker-compose.langfuse.yml config` 语法校验通过（若宿主机支持 Docker）。

---

### Milestone C2：正式业务链全面切单 Codex + 退役旧 Runner

> 按 Astra Grill 建议拆为 4 个独立可验收提交（2A → 2B/2C → 2D → 2E），确保业务零静默退化。

#### C2.1（对应 2A）：剥离旧 Runner 中的业务能力与公共直调协议
- **主责**：Astra（独立 Worktree）
- **改动范围**：
  - 将 `cc_cli.py` 中的 9 类任务业务 Prompt 契约（含 `_MULTI_SCREEN_RUNTIME_PROTOCOL`、`.pf-page-<slug>` 隔离、`.context/source_pages/`、MasterGo 契约、离线底线与安全契约）抽至 `app/harness/profiles.py`（支持动态生成 UI 展示用冻结契约，消除文案漂移）；
  - 将 `run_manager.py` 中的业务任务判定（`is_design_reconstruction`、`is_flow_task`、`should_run_visual_rsi`、`should_verify_interactions`）彻底与 `engine_type` 解耦（解决 G01）；
  - 盘点并迁出 `static_batch.py:164-421` 中仍被使用的确定性视觉几何分析与布局校准逻辑至 `app/rendering/` 或 `app/layers/`，无调用路径的旧模型补偿逻辑列出明确退役清单（解决 G05 / R21）；
  - 抽出公共轻量直调网关协议函数（消除 `visual_rsi.py:20` 对 `deconstruct.py` 5 个私有函数的反向导入，解决 G06）。
- **硬性验收标准**：
  - [ ] `grep -rn "from app.deconstruct import _" backend/app/visual_rsi.py` 为空；
  - [ ] 新增任务识别与 9 类 Prompt 契约单测（验证 Flow 隔离规则、MasterGo 路径、Prefix-Cache 稳定前缀均不丢失）；
  - [ ] `./scripts/check.sh --backend` 与 `test_v0_visual_rsi.py`、`test_phase5_mastergo.py`、`test_static_batch.py` 全绿。

#### C2.2（对应 2B + 2C）：`run_manager.py` 全业务链切单 Codex + 完整候选快照回滚 + Langfuse Trace/Score
- **主责**：Astra（独立 Worktree）
- **改动范围**：
  - `run_manager.py` 的普通创建、增量迭代、基线回退、Redesign、MasterGo 重建、多屏 Flow、V0 视觉重建与多轮 Visual RSI 全面切入 `codex_adapter`；
  - **修复 G03**：RSI 阶段先约束可变产物集合并升级为**完整候选文件清单快照回滚**（同步恢复修改文件并删除退化轮新增的脏文件），保证回滚后重渲染结果与 `version_write()` 发布产物完全一致；
  - **接通 Langfuse 遥测**：按 `Trace(prototype.run) → round_N(codex.exec / render / pixel_fidelity / visual_critic / interaction_check) → candidate_selection → version_commit` 上报 Span、Usage 与轮次/终态 Scores；严格守住 `commit_version()` 不可逆成功边界（遥测失败绝不影响成功状态）；
  - 清理 `run_manager.py` 与 `visual_rsi.py` 中的 `deepseek-flash` 模型硬编码特判，统一查 `ModelProfile`。
- **硬性验收标准**：
  - [ ] 回归测试覆盖：普通创建、带新参考图迭代（resume `-i`）、Redesign、基线回退、MasterGo V1+后续迭代、2+ 页 Flow 联调、RSI 首轮通过、RSI 第 2 轮新增文件后退化并**完整回滚到第 1 轮（无残留脏文件）**、微校准入选、Critic 不可用降级（不上传 0 分）、历史 Claude Session 自动忽略新开会话、提交后遥测故障仍返回 `success`；
  - [ ] `test_stability_s1.py` / `s2.py` / `s3.py` / `test_v0_visual_rsi.py` / `test_mvp_suite.py` 全绿。

#### C2.3（对应 2D）：SFS（`v12 / zh / selection`）与 6 处轻量直调 API 统一收口
- **主责**：Astra（独立 Worktree）
- **改动范围**：
  - `sfs_manager.py` 解除 `get_agent_runner("cc_cli")` 硬编码，切入 `codex_adapter`（使用任务级临时 `CODEX_HOME`）；
  - 注入 Skill 前自动清洗/规范化 Claude 专属工具头声明，明确告知 `static-facts.json` 已就绪，为 `extract_html_facts.py` 补充超时与子进程清理；完整保留 `v12`、`zh`、`selection`（`interactions.json`）三类输出校验与用户 Skill 覆盖；
  - 统一 `llm_probe.py`、`visual_rsi.py` Critic、`layers/layer_review.py`、`prototype.py`、`commit_suggester.py`、`interaction_doc.py`（含 `interaction-sections`）的 `ModelProfile` 协议能力选择、错误分类与 Langfuse 遥测上报。
- **硬性验收标准**：
  - [ ] `sfs_manager.py` 不再出现 `"cc_cli"`；
  - [ ] 新增回归覆盖 `v12`、`zh`、`selection`、用户 Skill 覆盖、`extract_html_facts.py` 超时保护、以及直调 API 遥测脱敏与 fail-open；
  - [ ] `./scripts/check.sh --backend` 全绿，140 条路由契约零差异。

#### C2.4（对应 2E）：前端设置迁移、生产镜像升级、测试迁移与彻底删除旧 Runner
- **主责**：Neon（前端 `ApiKeyModal` / `PromptConfigModal` / `types.ts` + `Dockerfile` + `deploy/docker-compose.prod.yml`）+ Astra（后端 `routers/settings.py` / `routers/system.py` / 16–20 组测试迁移 + 删除旧 Runner）
- **改动范围**：
  - 后端 `routers/settings.py` 与 `routers/system.py`：新增 `effective_settings` / `capabilities`（明确区分用户显式偏好、生效模型与系统默认模型）；`system.py` 健康/诊断信息同步暴露 `codex_cli_available` 与视觉渲染环境状态（`chromium_available`）；`config.py` 移除 `Literal["cc_cli"]` 限制；
  - 前端 `ApiKeyModal.tsx`、`PromptConfigModal.tsx`、`types.ts`：消除保存 Key 时把旧默认 Claude 模型回写进 `preferred_model` 的 bug；隐藏已废弃 Claude 专属参数（兼容读取旧持久化 `harness_json` 不丢失数据）；冻结契约文本直接消费后端动态返回；
  - 生产部署：升级 `Dockerfile`（锁版本安装 `@openai/codex@<pinned>` + 安装 Playwright Chromium 及其系统依赖 + `fonts-noto-cjk` + `imagemagick` + 启动验证）与 `deploy/docker-compose.prod.yml`（切单 Codex 配置与默认模型）；
  - 测试迁移与瘦身清理：将 16–20 个受影响测试迁至新 Adapter 契约后，**彻底删除** `cc_cli.py`、`direct_anthropic.py`、`static_batch.py` 及剩余 `deepseek-flash` 硬编码。
- **硬性验收标准**：
  - [ ] `ls backend/app/runners/` 仅保留极简兼容壳或完全收敛至 `app/harness/`；仓库内无 `deepseek-flash` 业务硬编码；
  - [ ] 前端 `npm run typecheck`、`npm run lint`（0 errors）、`npm test`、`npm run build` 全绿；
  - [ ] 后端全量核心门禁 `./scripts/check.sh --all` 全绿，路由契约 140 条零意外差异；
  - [ ] 生产镜像 10 项验收清单（见 RFC 第九节：`codex --version`、非特权权限、沙箱启动、Pillow/OpenCV、Playwright Chromium、Noto CJK 渲染、一次完整 V0 重建、取消无僵尸进程、`--workers 1`）通过或逐项记录实测证据。

---

### Milestone C3：设计稿拆图元 Agent 化 + 异步 SSE 流式进度

#### C3.1：确定性拆图元管线抽离 + Codex 工具裁切与 `view_image` 自检
- **主责**：Astra（独立 Worktree）
- **改动范围**：
  - 抽离并独立单测现有确定性拆图元管线（图像缩放、**单一显式 `coordinate_space` 坐标契约**、`catalog_rank` 60 图元接触表、`deconstruct.py:566` 7 步确定性后处理、共享图元 `matched_element_id` 合法性及已删除过滤后校验、空结果成功语义）；
  - 实现拆图元 Codex 执行器：固定只读 `input/`（`design.png`、`catalog.png`、`catalog.json`）+ 显式已验证 Python 解释器路径的 `tools/crop.py` + `scratch/` 临时自检图 + `view_image` 复核 + 硬超时/工具调用事件计数上限/磁盘预算 + 结构化 `result.json` 输出 + 任务结束清理临时目录；正式 NAS 裁片仍由服务端在用户确认后生成。
- **硬性验收标准**：
  - [ ] 确定性管线独立单测全绿（含坐标空间双向映射、非法/已软删除 `matched_element_id` 被拒绝、空结果合法返回）；
  - [ ] Codex 拆图元单测验证：工具脚本使用显式 Python 解释器（不依赖 PATH）、超步数/超时强制终止且不残留子进程与临时目录。

#### C3.2：`DeconstructJob` 数据表、`deconstruct_manager.py`、异步 SSE 端点与 Nginx 配置
- **主责**：Astra（独立 Worktree）
- **改动范围**：
  - `backend/app/models.py` + `backend/app/database.py` 新增轻量 `DeconstructJob` 表（不存明文密钥、环境变量或图片 Base64）与重启孤儿任务中断恢复；
  - 新增 `backend/app/deconstruct_manager.py`（并发槽位、独立短生命周期 DB Session、SSE 总线与 `afterSeq` 回放、显式取消、与 `delete_project` 锁协调、Langfuse Trace 上报）；
  - `backend/app/routers/deconstruct.py` 新增 4 个端点：
    - `POST /api/projects/{project_id}/deconstruct/jobs`（202）
    - `GET /api/projects/{project_id}/deconstruct/jobs/{job_id}`
    - `GET /api/projects/{project_id}/deconstruct/jobs/{job_id}/stream?afterSeq=N`（鉴权后立刻释放 DB Session，流式期间 0 空闲 DB 连接）
    - `POST /api/projects/{project_id}/deconstruct/jobs/{job_id}/cancel`
  - 保留原 `POST /api/projects/{project_id}/deconstruct/extract` 复用同一执行内核并释放长请求 DB 连接，保持向后兼容；保持 `finalize-kinds` 路由挂载顺序不变；
  - 更新 `deploy/nginx.conf`：SSE 无缓冲规则覆盖 `/api/runs/.+/stream`、`/api/sfs-runs/.+/stream` 以及 `/api/projects/.+/deconstruct/jobs/.+/stream`。
- **硬性验收标准**：
  - [ ] 并发 SSE 探针验证：拆图元 SSE 空闲连接占用 DB 连接数 **= 0**；
  - [ ] 路由契约对比确认：原有 140 条路由零回归，仅净增 4 条 `/deconstruct/jobs*` 路由且 0 重复；
  - [ ] 覆盖测试：越权 403/404、断线 `afterSeq` 回放、显式取消终止子进程、重启恢复、项目删除协调、原 `/extract` 同步兼容。

#### C3.3：前端拆图元异步 Hook 与流式进度 UI
- **主责**：Neon
- **改动范围**：
  - 抽离 `frontend/src/hooks/useDeconstructJob.ts` 与 `frontend/src/utils/deconstructNodes.ts`（`mapExtractResultToNodes`），接入 `POST /jobs` + SSE 实时进度卡片 + 断线恢复 + 取消按钮；
  - 联合守卫 `pageSession + requestCounter + projectId + sourceHash + jobId + localEditVersion`：任务 A 迟到不覆盖任务 B，且不覆盖用户在等待期间手工画的框；保留既有共享图元匹配、纹理默认勾选、50 项上限与空结果提示；
  - 新增前端单测覆盖迟到任务防覆盖、手工画框保护与取消收尾。
- **硬性验收标准**：
  - [ ] `npm run typecheck`、`npm run lint`（0 errors）、`npm test`、`npm run build` 全绿；
  - [ ] 单测复现并拦住：A 任务关闭后启动 B 任务时 A 的迟到事件不清除 B 的 extracting 状态；用户等待期手工画框后旧任务返回不覆盖手工框。

---

### Milestone C4：Langfuse v3 离线评测集与最终收官验收

#### C4.1：11 类 Golden Dataset、确定性 Score 体系与独立终审
- **主责**：Astra + Neon
- **改动范围**：
  - 建立 `backend/scripts/run_langfuse_eval.py` 与首批脱敏样本清单（覆盖 11 类业务场景：纯文字、密集设计稿、多参考图、MasterGo、Flow、多轮迭代、RSI、SFS、选区交互文档、拆图元、故障样本），每样本固化不可变输入快照与元信息（CLI 版本、模型、Prompt 指纹、评分算法版本、浏览器/字体环境）；
  - 确定性评分自动写入 Langfuse Scores，并输出模型/Prompt 对比汇总报告（首轮可交付率、视觉分、动作覆盖率、BBox 匹配率、P50/P95 耗时、单原型对账成本）；
  - 同步更新 `docs/ARCHITECTURE.md`、`AGENTS.md`、`README.md` 反映最终单 Codex + Langfuse 架构；
  - 执行全量门禁 + 独立只读外审拿到 **`PASS`**。
- **硬性验收标准**：
  - [ ] 离线确定性回放模式（零 LLM 调用）可在本地/CI 一键跑通并输出指标汇总；
  - [ ] 接入真实自部署 Langfuse v3 后，完整演示 1 条生成/RSI Trace、1 条 SFS/交互文档 Trace、1 条拆图元异步 Trace 的端到端链路与 Score 展示；
  - [ ] `./scripts/check.sh --all` + 跨提交路由契约 + 独立复审 **`PASS`**。

---

## 4. 风险门禁与推进节奏约定

- **串行小步、逐段合入**：严格按 `C1.1 → C1.2 → C2.1 → C2.2 → C2.3 → C2.4 → C3.1 → C3.2 → C3.3 → C4.1` 串行推进；每个子里程碑独立审查、独立验收、独立提交，随时可 `git revert`，不阻塞主干。
- **实测驱动的早验证原则**：在进入 `C2.2` 全面切换前，必须先用真实内网网关跑通一次 `codex-cli 0.180.0` 的真实 JSONL（核实 `usage` 字段、`-i` 挂图、`--sandbox workspace-write` 与 Responses 协议实际表现），避免带着假设推进后续阶段。

---

## 5. 实施收官状态与宿主机联调清单

| 子里程碑 | 状态 | 对应提交 | 关键交付与验证 |
| --- | --- | --- | --- |
| RFC & 规划基线 | ✅ 已完成 | `ad9e184` | 冻结 Proposal v2 与 C1.1–C4.1 规格 |
| **C1.1** | ✅ 已完成 | `232a2f3` | `app/harness/` 底座、`CodexAdapter`、6 个 JSONL fixtures、26 项单测 |
| **C1.2** | ✅ 已完成 | `9e623a3` | Langfuse v3 SDK 锁版本、fail-open `telemetry.py`、13 项单测、`deploy/docker-compose.langfuse.yml` |
| **C2.1** | ✅ 已完成 | `6fed69d` | 9 类业务 Prompt 契约、`static_geometry.py`、`llm_gateway.py`、41 项单测 |
| **C2.2** | ✅ 已完成 | `c04648a` | `run_manager.py` & Visual RSI 切单 Codex、完整候选文件回滚、Langfuse Trace/Score、10 项单测 |
| **C2.3** | ✅ 已完成 | `b45312c` | `sfs_manager.py` & 6 处轻量直调统一收口与遥测、21 项单测 |
| **C2.4** | ✅ 已完成 | `332f63d` | 删除 3 个旧 Runner（净删 1,046 行）、设置/健康能力接口、前端 `ApiKeyModal`、`Dockerfile` 锁定 `@openai/codex@0.180.0` |
| **C3.1** | ✅ 已完成 | `1ab0a82` | 确定性拆图元管线抽离（`source_pixels`）与 `deconstruct_codex.py` 受控裁切/预算/自检、19 项单测 |
| **C3.2** | ✅ 已完成 | `5022ef8` | `DeconstructJob` + `DeconstructJobEvent`、`deconstruct_manager.py`、4 个异步 SSE 端点（0 空闲 DB 连接）、`deploy/nginx.conf`、8 项单测 |
| **C3.3** | ✅ 已完成 | `189868b` | 前端 `useDeconstructJob` + 6 重防迟到/防覆盖手工画框控制器 + 流式进度 UI + 4 项单测 |
| **C4.1** | ✅ 已完成 | 本次收官提交 | 11 类 Golden Dataset、离线评测与 Langfuse Score 脚本、`README`/`AGENTS`/`ARCHITECTURE` 刷新与全量门禁升级 |

> **需在具备 Docker 与企业内网网关的宿主机补跑的 3 项真机冒烟**（本地开发机未安装 Docker CLI 且离线门禁不调用真实 LLM）：
> 1. **生产镜像构建与运行检查**：`docker compose --env-file .env.prod -f deploy/docker-compose.prod.yml up -d --build` 后核验 `codex --version`（`0.180.0`）、Chromium/Noto CJK 渲染与 `--workers 1`。
> 2. **自部署 Langfuse v3 栈验证**：`cp deploy/.env.langfuse.example deploy/.env.langfuse && docker compose --env-file deploy/.env.langfuse -f deploy/docker-compose.langfuse.yml up -d`，在业务 `.env` 开启 `LANGFUSE_ENABLED=true` 并填入公私钥。
> 3. **离线评测一键推分验证**：`cd backend && PYTHONPATH=. uv run --locked python scripts/run_langfuse_eval.py --mode offline --dataset-run-name prod-smoke --push-langfuse`，确认 Langfuse UI 收到 11 条 Trace 与对应 Scores，并在 UI 实测 1 条原型生成/RSI、1 条 SFS、1 条异步拆图元全链路。
