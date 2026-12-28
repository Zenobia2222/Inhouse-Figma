# ProtoForge 统一 Codex Harness 与可观测性瘦身改造方案（RFC v2 · Astra Grill 修订版）

> **基线提交**：`e278197`（`main`）  
> **配套实施规划**：[`CODEX_HARNESS_MILESTONES.md`](./CODEX_HARNESS_MILESTONES.md)（C1.1–C4.1 详细拆分、责任分工与硬性验收门禁）  
> **评审状态**：**方向通过，经 Astra 源码级深度 Grill 修订（补齐 10 项 P0 隐性耦合与 R7–R22 风险），具备开工条件**  
> **核心理念**：**不重复造轮子**——通用 Agent 循环交给单一现成引擎（**Codex CLI**），观测/成本/Prompt版本/评测交给自部署 **Langfuse v3**，ProtoForge 自己只维护极薄的**声明式配置层 + 统一 Adapter + 独家领域业务闭环**（设计稿、多屏 Flow、视觉 RSI 品控、版本锁与 SFS/拆图元业务契约）。

---

## 一、起因：为什么现在要做这件事？

1. **产品能力已足够丰富，但底层 AI 执行与观测“各自为战”**：原型生成、视觉精修、SFS/交互文档、设计稿拆图元四条主线分散在 4 套 Runner、多处模型硬编码与各自为政的直调代码中。
2. **绝不自研重型通用 Agent 框架或自研观测后台**：通用文件编辑循环、上下文压缩、Prefix-Cache 与工具执行交给成熟 CLI（**Codex CLI**，本机已验证 `codex-cli 0.180.0`）；Trace、Token、成本、Prompt 版本与离线 Evals 交给独立 Docker Compose 部署的 **Langfuse v3**。
3. **瘦身必须守住业务等价性（Grill 核心共识）**：瘦掉的是旧 Runner 的通用工具循环与重复胶水，**绝不能把藏在旧 Runner 里的独家业务能力（Flow 隔离协议、V0 视觉重建与 RSI 回滚、确定性视觉几何分析、拆图元后处理管线）一起误删**。

---

## 二、原来的问题（基于 `e278197` 双引擎源码实证）

### 2.1 架构与工程债现状
| 维度 | 现状问题 | 代码实证 |
| --- | --- | --- |
| **1. 四套 Runner 重复造轮子** | 并存 `cc_cli.py`（842 行）、`codex_cli.py`（379 行）、手搓 32 轮循环的 `direct_anthropic.py`（555 行）、`static_batch.py`（~550 行），超 **2,300 行**重叠执行胶水。 | `backend/app/runners/` |
| **2. 业务能力与模型脾气深度耦合** | 精确 `deepseek-flash` 特判 5 文件 8 处（含 `startswith("deepseek-")` 与协议前缀推测更多）；`sfs_manager.py:495` 写死 `get_agent_runner("cc_cli")`；`visual_rsi.py:20` 反向导入 `deconstruct.py` 5 个私有函数。 | `run_manager.py`, `sfs_manager.py:495`, `visual_rsi.py:20` |
| **3. Adapter 契约过瘦、无法记账** | `BaseAgentRunner.run()` 只返 `session_id: str`；`codex_cli.py` 未解析 `turn.completed.usage`、未验证终态事件、仅凭进程退出码判成功；错误归类靠字符串匹配。 | `runners/base.py:148`, `runners/codex_cli.py`, `run_manager.py:724` |
| **4. 子进程隔离与配置串扰隐患** | `cc_cli.py` / `codex_cli.py` 均透传全量 `**os.environ`（泄漏 `DATABASE_URL`、`JWT_SECRET`、`KEY_ENCRYPTION_SECRET`、LDAP 密码）；用户级 `<user_home>/.codex/config.toml` 在同用户多任务并发时互相覆写；Codex 绕过沙箱。 | `cc_cli.py:652`, `codex_cli.py:41/217`, `run_manager.py:1702` |
| **5. 拆图元为单次同步盲猜** | `POST /api/projects/{id}/deconstruct/extract` 同步等待单次 VLM 输出 JSON，模型看不到裁切结果无法自检；且长请求期间占用 DB Session。 | `routers/deconstruct.py`, `deconstruct.py:617` |
| **6. 无全链路观测与可量化评测** | 改 Prompt / 换模型 / 调视觉算法全靠体感；无法量化首轮可交付率、视觉退化率与单原型成本。 | `visual_rsi.py`, `logging_setup.py` |
| **7. 生产容器与代理配置滞后** | `Dockerfile` 装的是未锁版本的 Claude CLI 且缺 Chromium / Noto CJK / ImageMagick；`docker-compose.prod.yml` 写死 `LLM_DEFAULT_ENGINE=cc_cli`；`deploy/nginx.conf:18` 仅对 `/api/runs/.+/stream` 关闭缓冲（未覆盖 SFS 与拆图元 SSE）。 | `Dockerfile`, `deploy/docker-compose.prod.yml`, `deploy/nginx.conf:18` |

### 2.2 Astra Grill 挖出的 10 项必须前置解决的 P0 隐性坑（G01–G10）
1. **G01（V0 RSI 被 Codex 绕过）**：`run_manager.py:1744` 写死 `self.png_rebuild = (self.engine_type == "cc_cli" and _is_v0_static_reconstruction(self.ctx))`，直接切 Codex 会静默跳过整个 V0 视觉重建、多轮 Visual RSI 与联合交互优化。
2. **G02（Codex 忽略 `prompt_override`）**：`codex_cli.py:86` 始终走 `_build_minimal_codex_prompt(ctx)` 拼 `ctx.prompt`，完全不消费 RSI 每轮写入的 `prompt_override` 和反馈图（最佳渲染图、差异图）。
3. **G03（RSI 四文件回滚 vs Codex 自由布局冲突）**：`run_manager.py:75` 仅回滚 `_RSI_FILES = ("index.html", "styles.css", "data.js", "app.js")`，而 Codex 允许自由组织目录，退化回滚时会残留第 2 轮多余文件导致发布污染。
4. **G04（Codex `resume` 支持 `-i` 但代码漏传）**：已实测 `codex-cli 0.180.0` 的 `exec resume` 明确支持 `-i/--image <FILE>`，但 `codex_cli.py:176` 仅在新会话传 `-i`、resume 分支漏传，且 `baseline_version > 0` 条件会阻止 V0 RSI（`baseline_version == 0`）续会话。
5. **G05（核心业务协议藏在旧 Runner 里）**：多屏 Flow 隔离协议（`.context/source_pages/<slug>/`、`.pf-page-<slug>`、`data-pf-logic`）藏在 `cc_cli.py:229-346`；确定性视觉几何/布局校准逻辑藏在 `static_batch.py:164-421`——必须先剥离成平台公共业务能力再删旧 Runner。
6. **G06（多处轻量直调 API 协议未覆盖）**：`llm_probe.py`、`visual_rsi.py:1254`、`layers/layer_review.py:425`、`prototype.py:165`、`commit_suggester.py:109`、`interaction_doc.py:49`（含 `interaction-sections`）仍走 Messages / Chat Completions；且 `documentFeatures.ts` 默认 `showLegacySfs = false`（生产 UI 默认走 `selection` 交互文档）。
7. **G07（Session / 配置 / 前端默认值串扰）**：历史 Claude `session_id` 不可传给 `codex exec resume`；用户级 `CODEX_HOME` 并发互覆；`ApiKeyModal.tsx:126` 会把后端展示的旧默认 `locked_model`（Claude）在保存 Key 时固化成用户的 `preferred_model`。
8. **G08（`workspace-write` 仅管写、不防跨目录读，且探测 PATH 无 `python3`）**：`codex sandbox` 只读探测证实根文件系统只读但未阻断工作区外读取，且默认 PATH 未含 `python3`——拆图元裁切脚本必须显式指定已验证的 Python 解释器路径，且生产需配合目录权限与凭据隔离。
9. **G09（生产镜像视觉环境缺失）**：`Dockerfile` 缺少 Chromium/Playwright 浏览器、Noto CJK 字体、ImageMagick 及 Codex 沙箱验收，本地通过不代表容器内 Visual RSI 可运行。
10. **G10（仅靠退出码判成功不可靠）**：`codex_cli.py` 未验证终态 `turn.completed`，且 `stdin.write`/`drain()` 在异常清理块之外，启动期取消可能残留子进程。

---

## 三、本次要做的事情（修订后目标架构与 4 步实施路线）

### 3.1 极简目标架构边界

```text
backend/app/
├── harness/                  # 极薄公共配置 + 唯一 Adapter + 观测层
│   ├── __init__.py           # 100% 兼容原 app.harness 全部导出
│   ├── settings.py           # HarnessSettings 兼容反序列化 + effective_settings/capabilities
│   ├── profiles.py           # 声明式 TaskProfile (9类任务契约) + ModelProfile (协议/能力) + 模板指纹
│   ├── codex_adapter.py      # 唯一 Agent Adapter: TaskSpec -> 最小安全环境/独立Home/沙箱 -> StreamEvent + RunResult
│   └── telemetry.py          # Langfuse v3 薄封装: 有限缓冲队列 + put_nowait + 脱敏 + fail-open + 确定性 Trace ID
├── run_manager.py            # 保留生成、RSI、完整候选快照回滚与提交控制权（彻底剥离 engine_type 业务判断）
├── sfs_manager.py            # SFS (v12/zh) + 交互文档 (selection) 业务编排
├── deconstruct.py            # 保留确定性视觉管线（坐标映射、catalog_rank 接触表、7步后处理、后校验）
├── deconstruct_manager.py    # 轻量异步 DeconstructJob 生命周期 + SSE 总线（0 空闲 DB 连接）
└── visual_rsi.py / layers/   # 视觉评估与确定性校准（剥离对 deconstruct 私有函数的依赖）
```

**三项核心契约升级**：
- **统一 `TaskSpec`（输入）**：显式携带 `task_kind`、`prompt`（统一消费精修 `prompt_override`）、`attachments[]`（区分原稿/当前渲染/差异图/接触表，新会话与 `resume` 均透传 `-i`）、`session_policy`（解耦 `baseline_version`）、`deadline`、`output_contract`；遵循 Prefix-Cache 稳定前缀置顶纪律。
- **独立隔离 Home**：页面级持久会话用隔离的页面级 `CODEX_HOME`（会话绑定 `user + page + gateway + model + engine` 校验，自动忽略历史 Claude Session）；SFS 与拆图元用任务级临时 `CODEX_HOME`；`config.toml` 原子写入。
- **独立 Langfuse v3 栈**：在 `deploy/` 提供独立 Compose（`langfuse-web` + `langfuse-worker` + 独立 `postgres` + `clickhouse` + `redis` + `minio`），ProtoForge 启动与运行零强依赖 Langfuse；`telemetry.py` 将 `run_id` 确定性映射为合法 OTel Trace ID，挂载层级 `Trace(prototype.run) → round_N(codex.exec / render / pixel_fidelity / visual_critic / interaction_check) → version_commit`，Visual RSI 评分分别挂载到轮次 Observation 与最终 Trace，严禁上报完整源码/截图/API Key/Cookie。

### 3.2 四步渐进落地计划与硬性出口条件

#### Step 1：建好单引擎 Adapter 底座、Langfuse v3 与真实能力基线
- **1A 基线冻结**：保存 140 条路由契约基线；清点 `cc_cli.py` / `static_batch.py` 中必须保留的业务能力清单；建立脱敏 Codex JSONL fixtures（成功/失败/重试/取消/超时/无终态）。
- **1B `app/harness/` 落地**：实现 `settings.py`、`profiles.py`、`codex_adapter.py`（最小白名单环境变量、`workspace-write` 沙箱、独立 Home、`resume` 透传 `-i`、`stdin` 纳入清理保护、可选 `usage` 解析、终态 `turn.completed` 校验与结构化 `FailureCategory`）。
- **1C Langfuse v3 接入**：在独立 worktree 验证 Python 3.12 + `uv.lock` 依赖兼容性并导出 `requirements.txt`；落地 `telemetry.py`（no-op + 有限缓冲 + 脱敏 + fail-open）与独立 Langfuse v3 Compose。
- **出口条件**：`from app.harness import ...` 零回归；Langfuse 未配置/不可达时零业务影响；resume 新图进入 `argv`、同用户并发配置不串扰、CLI 取消/超时无僵尸进程全部有单测覆盖。

#### Step 2：正式业务链全面切单 Codex（拆为 2A–2E 五个独立可验收子步）
- **2A**：从 `cc_cli.py` / `static_batch.py` / `deconstruct.py` 拆出公共业务契约（9 类任务 Prompt 模板含 Flow 隔离协议、确定性视觉几何分析、公共轻量直调协议函数），使任务识别完全独立于 `engine_type`。
- **2B**：普通生成、迭代、回退、Redesign、MasterGo 切入 `codex_adapter`（旧 Claude Session 自动重置）。
- **2C**：恢复 V0 视觉重建与多轮 RSI（精修 `prompt_override` + 渲染/差异图附件透传 + **完整候选文件清单快照回滚** + 交互保护）。
- **2D**：SFS（`v12 / zh / selection`，规范化 Skill 去除 Claude 专属工具头 + 事实提取超时保护）与轻量直调链（Visual Critic、`llm_probe`、`commit_suggester`、`interaction_doc`）统一协议与遥测。
- **2E**：前端设置迁移（区分显式偏好/生效模型/默认模型，消除 `ApiKeyModal` 回写旧 Claude 默认值，前端按后端 `capabilities` 展示有效项）、更新 `Dockerfile`（锁版本 `@openai/codex` + Chromium + Noto CJK + ImageMagick 端到端验收）与 `docker-compose.prod.yml`、迁移 16–20 组测试后彻底删除旧 Runner。

#### Step 3：拆图元 Agent 化 + 异步 SSE 流式（拆为 3A–3D）
- **3A**：提取并独立单测现有确定性拆图元管线（缩放、单一显式坐标系 `coordinate_space`、`catalog_rank` 60 图元接触表、7 步视觉后处理、共享图元合法性后校验）。
- **3B**：接入 `codex_adapter`（只读 `input/` + 显式解释器路径的 `tools/crop.py` + `scratch/` 临时自检图 + `view_image` 复核 + 硬超时/工具事件计数/磁盘预算），正式 NAS 裁片仍由服务端在用户确认后生成。
- **3C**：新增轻量 `DeconstructJob` 表与 4 个异步端点（`POST .../deconstruct/jobs` 202、`GET .../jobs/{id}`、`GET .../jobs/{id}/stream?afterSeq=N` 0 空闲 DB 连接、`POST .../jobs/{id}/cancel`），保留原 `POST .../deconstruct/extract` 复用同一执行逻辑保持兼容；同步补齐 `deploy/nginx.conf` 对 SFS 与拆图元 SSE 的无缓冲配置。
- **3D**：前端抽离 `useDeconstructJob()` 与 `mapExtractResultToNodes()`，用 `pageSession + requestCounter + projectId + sourceHash + jobId + localEditVersion` 防止迟到任务覆盖用户手工画框。

#### Step 4：Langfuse v3 Dataset 评测集与回归收口
- 构建覆盖 11 类业务样本（纯文字、密集设计稿、多参考图、MasterGo、Flow、多轮迭代、RSI、SFS、选区交互文档、拆图元、故障样本）的脱敏 Golden Dataset 与不可变输入快照。
- 优先将现有确定性指标（Pixel/Critic/Overall Fidelity、交互通过率、动作覆盖率、BBox/匹配准确率、耗时与对账后的网关成本）写入 Langfuse Scores，形成持续量化迭代闭环。

### 3.3 明确不做的事情
- ❌ 不自研通用 Agent 工具循环、上下文压缩或插件微内核。
- ❌ 不自研 Trace/成本/评测前端页面（全由 Langfuse 承担）。
- ❌ 不借机引入分布式队列/多 Worker，保持单 Worker 架构一致性基线。

---

## 四、可能的收益

| 收益维度 | 具体表现 | 确定性 |
| --- | --- | --- |
| **1. 架构瘦身与边界清晰** | 4 套通用 Runner 收敛为 1 套 `codex_adapter`，删除重复工具循环与模型硬编码特判，同时把真正值钱的业务协议（Flow、RSI、拆图元后处理）从 Runner 中解放为清晰资产。 | **高（确定）** |
| **2. 拆图元精度与体验双提升** | 从单次同步盲猜升级为“工具裁切 + `view_image` 自检 + 实时 SSE 进度卡片”，并保留全部确定性后处理与共享图元匹配精度。 | **中高（需实测验证）** |
| **3. 全链路可观测与量化迭代** | 通过 Langfuse v3 统一呈现 4 条业务线的 Trace、轮次评分、耗时、故障分类与成本（经网关对账），告别凭体感调 Prompt/换模型。 | **高（确定）** |
| **4. 安全性与稳定性加固** | 封死子进程全量环境变量泄漏、消除用户级 `CODEX_HOME` 并发覆写、补齐 `resume` 传图与 RSI 完整候选回滚、解决 `extract` 长连接占 DB 池问题。 | **高（确定）** |

---

## 五、全量风险清单与控制措施（R1–R22）

| 编号 | 风险描述 | 严重度 | 控制措施 |
| --- | --- | --- | --- |
| **R1** | 16–20 个旧测试耦合旧 Runner，直接删除导致回归大面积断裂 | 高 | Step 2 分 2A–2E 渐进切换，核心行为全绿迁移后再删旧 Runner |
| **R2** | 拆图元切 Codex 耗时上升（10s→30–90s）引发超时或卡顿 | 高 | 独立 `DeconstructJob` + SSE 流式进度 + 硬超时/工具计数/磁盘预算 |
| **R3** | 拆图元共享图元匹配（`matched_element_id`）回退 | 中 | 保留 `catalog_rank` 接触表 + 7 步确定性后处理 + 后端 ID 合法性后校验 |
| **R4** | Langfuse v3 自部署（6 容器含独立 PG/ClickHouse/Redis/MinIO）运维重量 | 中 | 独立 Compose 部署，独立卷/备份/资源限制，主业务零启动依赖 |
| **R5 / R17** | Codex 沙箱权限放大、`workspace-write` 不防跨目录读、凭据泄漏 | 高 | 最小白名单环境变量 + 原子配置 + 禁止回退危险模式 + 容器权限矩阵验收 |
| **R6 / R14** | 生产镜像缺 Codex/Chromium/中文字体/ImageMagick 或沙箱不可用 | 高 | 锁版本 `@openai/codex` + 补齐视觉依赖 + 10 项生产镜像端到端验收 |
| **R7** | 单 Codex 导致 V0 RSI 与联合优化被静默跳过（G01） | **P0** | 业务任务识别彻底剥离 `engine_type` 判断 |
| **R8** | RSI 精修 `prompt_override` 与 `resume` 新图片未实际传入（G02/G04） | **P0** | 统一 `TaskSpec.prompt` 与 `attachments[]`，对子进程 stdin/argv 写契约测试 |
| **R9** | Codex 自由文件布局导致 4 文件 RSI 回滚残留污染（G03） | **P0** | RSI 先约束产物集合，再升级完整候选文件清单快照回滚 |
| **R10 / R21** | Flow 隔离协议与确定性视觉能力随 `cc_cli`/`static_batch` 一起误删（G05） | **P0** | 2A 先剥离成独立业务模板与确定性模块并建独立回归，基准验证后再退役旧文件 |
| **R11** | 历史 Claude Session 与用户级 `CODEX_HOME` 并发串扰（G07） | **P0** | 页面级/任务级隔离 Home + 会话绑定归属校验，自动忽略历史 Claude Session |
| **R12** | 前端 `ApiKeyModal` 把展示默认模型回写覆盖用户偏好、展示与执行漂移 | 高 | 后端返回 `effective_settings/capabilities`，冻结契约由真实模板动态生成 |
| **R13** | 网关支持 Responses 不能证明 Critic/探测/交互文档直调协议可用（G06） | 高 | 独立验证直调协议与 `ModelProfile` 能力声明，不强行用 CLI 跑单次 JSON |
| **R15** | Langfuse SDK 依赖冲突或上报队列堆积阻塞单 Worker 事件循环 | 中 | 独立 worktree 锁版本验证 + 有限队列 `put_nowait` + 故障注入验收 |
| **R16** | Codex JSONL `usage` 字段不完整或缓存/推理 Token 重复计费 | 中 | 可选字段解析 + 保留脱敏原始字典 + 缺失记 `unknown` + 网关账单对账 |
| **R18** | 异步拆图元迟到回调覆盖用户手工画框或新任务状态 | 高 | 前端 `useDeconstructJob` 联合校验 `pageSession/requestCounter/jobId/editVersion` |
| **R19** | 拆图元缩放坐标系与原图坐标系混用 | 中 | 强制单一显式 `coordinate_space` 协议与坐标映射单测 |
| **R20** | Trace 可查看但缺不可变输入快照，无法真正复现离线评测 | 中 | 记录 CLI/模型/模板指纹/算法版本 + 脱敏不可变输入快照 |
| **R22** | Nginx 代理缓冲导致 SFS 与拆图元 SSE 卡顿/看似失效 | 高 | 同步更新 `deploy/nginx.conf` 覆盖全部 `/stream` 端点并做流式验收 |

---

## 六、已拍板决策

1. **Langfuse 自部署形态**：直接采用 **Langfuse v3 官方完整 Docker Compose 栈**（独立 Compose 含独立 PostgreSQL / ClickHouse / Redis / MinIO / web / worker，主应用异步 fail-open 接入）。
2. **拆图元交互形态**：采用 **独立轻量 `DeconstructJob` + 异步 SSE 流式进度**（0 空闲 DB 连接，保留 `/extract` 同步兼容）。
3. **旧 Runner 退役策略**：按 **2A–2E 渐进迁完业务能力与测试 → 全部出口条件绿灯后再删除旧 Runner**。
