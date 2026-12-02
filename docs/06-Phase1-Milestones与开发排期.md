# 智能交互需求管理平台 — Phase 1 开发 Milestones 与排期

> **版本与状态**：v0.9 冻结版（2026-12-01 · 全套 6 份文档统一轨道，待 M0 实测回填后升 v1.0）  
> **开发周期**：5 个工作日（2 人并行：**研发 A 后端+引擎+部署** / **研发 B 前端+沙箱+语音**）  
> **上游规格与设计**：[03-SFS规格](file:///E:/GHK/Code/RequirementPlatform/docs/03-Phase1-SFS软件功能规格说明书.md)（v0.9） / [04-DesignSpec](file:///E:/GHK/Code/RequirementPlatform/docs/04-Phase1-DesignSpec.md)（v0.9 冻结版）  
> **验收依据**：[05-Phase1-验收标准与测试清单.md](file:///E:/GHK/Code/RequirementPlatform/docs/05-Phase1-验收标准与测试清单.md)（v0.9 冻结版，`AC-01 ~ AC-22`）

---

## 一、Milestone 总览（M0 ~ M4）

| 里程碑 | 时间窗口 | 核心目标 | 覆盖 AC |
| :--- | :--- | :--- | :--- |
| **M0** | **Day 1 上午（0.5 天）** | 跑通 Claude CLI + New API 与 ASR 实验（回填白名单并升 `v1.0`）+ 搭建单仓脚手架 | 实验验证 + 文档转 `v1.0` |
| **M1** | **Day 1 下午 – Day 2（1.5 天）** | 打通 LDAP 鉴权、Workspace 持久化、共享图元库与前端三栏壳子 | `AC-01 ~ AC-07` |
| **M2** | **Day 3（1 天）** | 打通 `ClaudeCodeRunner`、校验与快照、10 并发/429 限流、SSE `afterSeq` 与 Trace 卡片 | `AC-08 ~ AC-11`, `AC-15 ~ AC-18a/18b`, `AC-22` |
| **M3** | **Day 4（1 天）** | 联调预览内联、统一 ZIP 导出、16kHz WAV 语音输入与纯文本 Pop 提醒 | `AC-12 ~ AC-14`, `AC-19 ~ AC-21` |
| **M4** | **Day 5（1 天）** | Docker Compose 生产部署（Linux+PG+NAS+Nginx HTTPS）与全量验收签收 | `AC-01 ~ AC-22` 全过 |

---

## 二、逐里程碑任务拆解与 Exit Gate

### M0（Day 1 上午 · 0.5 天）：引擎实验与单仓脚手架
- **研发 A（后端 + 引擎）**：
  1. **30 分钟实验**：在内网 Linux 环境实测 `claude -p --output-format stream-json --verbose` 连 New API 网关，验证【待定】工具白名单假设（测试禁用 `Bash` / 联网工具后是否可顺畅完成 HTML 生成），记录真实工具调用序列、Vision 支持度及耗时，**将确立的白名单回填 `04` 4.1 节与 `.env`（`AGENT_ALLOWED_TOOLS`）并同步全套文档升 `v1.0`**。
  2. Curl 验证内网 ASR `/ready` 与 `paraformer-large-asr-zh` 一次性 WAV 转写。
  3. 初始化 `backend/` FastAPI 骨架、`db.py`（SQLAlchemy 2.0 适配 SQLite WAL / PG）、6 张 ORM 表建表与 `.env.example`。
- **研发 B（前端）**：
  1. 初始化 `frontend/` React + Vite + TS 骨架，配置本地 dev proxy 到后端。
  2. 从 [智能交互需求管理平台 v0.0.5.html](file:///E:/GHK/Code/RequirementPlatform/assets/智能交互需求管理平台%20v0.0.5.html) 提取并改造 `PreviewRuntime` 为 `SandboxPreview.tsx`（去掉 3 档固定视口缩放，改为 100% 自适应窗口）。
- **Exit Gate（可运行标准）**：
  - 命令行成功用 New API 跑出 1 个无外链 HTML 并拿到 NDJSON 工具流；实测确定的 `AGENT_ALLOWED_TOOLS` 已回填 `04` 4.1 节，6 份文档同步升至 `v1.0`；
  - `backend` 与 `frontend` 本地同时启动，SQLite 自动建好 6 张表。

---

### M1（Day 1 下午 – Day 2 · 1.5 天）：LDAP 认证、Workspace 与常驻图元库
- **研发 A（后端）**：
  1. 实现 AD LDAP（Search + Bind）登录/登出与 HS256 JWT `HttpOnly` Cookie 中间件（含 `AUTH_LDAP_ENABLED=False` 开发开关）。
  2. 实现 `projects` CRUD + 路径穿越防护（UUID + `path.resolve`）+ `is_running` 删改拦截（`409`）。
  3. 实现 `shared_elements` CRUD + 6 个预置只读图元种子初始化 + SHA-256 图片落 NAS/本地存储 + 仅创建人改删鉴权。
- **研发 B（前端）**：
  1. 实现登录页（`LoginPage.tsx`）与未登录跳转。
  2. 实现响应式双栏 + 可折叠项目侧栏（`ProjectSidebar.tsx`）+ 鼠标拖拽分栏手柄。
  3. 实现主界面常驻可折叠图元素材区（`ElementBar.tsx`：搜索、新建/编辑、直接点选、发送自动清空）。
- **Exit Gate（覆盖 `AC-01 ~ AC-07`）**：
  - 用真实公司 LDAP 账号登录，新建项目、上传图元并验证跨用户改删返回 `403`。

---

### M2（Day 3 · 1 天）：AgentRunner、离线校验与 SSE 流式闭环
- **研发 A（后端）**：
  1. 实现 `BaseAgentRunner` + `ClaudeCodeRunner`（1 轮上文 : 1 个结果、锁定本地 `cwd`、`.context/elements/manifest.json` 快照、固定 `./assets/{sha256}.{ext}` 引用约定）。
  2. 实现全局并发上限 `MAX_CONCURRENT_RUNS=10`（超限快速返回 `429 TOO_MANY_REQUESTS`）、可配硬超时强杀、`lifespan` 启动僵尸任务清理。
  3. 实现 HTML 语法（`html5lib`/`lxml`）+ 外链标签拦截校验器、`.tmp+fsync+rename` 原子提交至 NAS（`parent_version` 血缘）及失败自动还原。
  4. 实现 `run_events` 持久化（脱敏过滤）+ `GET /api/runs/{id}/stream?afterSeq=0` SSE 补推 + `retry` + `error-report`。
- **研发 B（前端）**：
  1. 对话流实现结果卡片绑定（`Vn · 基于 Vk`）、点击卡片即时 Focus 并切换画布（纯前端临时态，下轮自动带该 `base_version`）。
  2. 实现 4 类标准 Trace 折叠卡片（`thinking / read / edit / validate` + 耗时）与 SSE `afterSeq` 刷新断线自动续接。
  3. 实现失败卡片“人话”提示、一键重试与脱敏报错下载按钮（含 `429` 并发提示）。
- **Exit Gate（覆盖 `AC-08 ~ AC-11`, `AC-15 ~ AC-18a/18b`, `AC-22`）**：
  - 网页发需求出 `V1`，再改出 `V2`，点 `V1` 卡片 Focus 回 `V1` 改出 `V3（基于 V1）`；中途 F5 刷新进度自动接续；触发超时或外链拦截时不占版本号且 `V3` 完好；并发超过 10 时立即返回 `429` 友好提示且不挂起、不占号。

---

### M3（Day 4 · 1 天）：预览内联、统一 ZIP、16kHz 语音与模型 Pop 提醒
- **研发 A（后端）**：
  1. 实现 `GET .../preview`（扫描 `./assets/{sha256}.{ext}` 按 Hash 读共享图元转为 Base64 临时内联）。
  2. 实现 `GET .../export` 统一 ZIP 打包（含带断网 CSP 的 `index.html` + `assets/` 下引用图片，不套 `srcdoc` 壳）。
  3. 实现 `POST /api/asr/transcribe`（转发内网 ASR `paraformer-large-asr-zh`，内存处理不落盘）及 `GET/PUT /api/config/model`（`supports_vision` 拦截校验）。
- **研发 B（前端）**：
  1. 实现 `VoiceRecorder.tsx`（Web Audio API 浏览器端直出 **16kHz 单声道 PCM16 WAV**，≤ 60s/10MB，识别文字追加进输入框，异常友好提示）。
  2. 实现 `ModelConfigModal.tsx`（`supports_vision = false` 保存触发 Pop 确认提醒，常驻图元区同步置灰提示）。
  3. 联调预览图元不裂图、重置试玩、全屏演示与「导出离线包（ZIP）」。
- **Exit Gate（覆盖 `AC-12 ~ AC-14`, `AC-19 ~ AC-21`）**：
  - 导出的 ZIP 拷贝到断网电脑解压双击 `index.html`，自适应窗口且图元图片清晰显示；`localhost` 录音转写追加文本正常。

---

### M4（Day 5 · 1 天）：Docker Compose 生产部署与全量签收
- **研发 A + 研发 B**：
  1. 编写 `deploy/Dockerfile`（Python 3.11 + Node 20 + Claude CLI）、`deploy/docker-compose.yml` 与 `deploy/nginx.conf`（HTTPS 终结 + SSE `proxy_buffering off`）。
  2. 部署至公司单台 Linux 宿主机，挂载宿主机 PG、`/data/work` 与公司 NAS `/mnt/nas/req-platform/`，验证真实内网 HTTPS 下语音录音与全链路运行。
  3. 对照 [05-Phase1-验收标准与测试清单.md](file:///E:/GHK/Code/RequirementPlatform/docs/05-Phase1-验收标准与测试清单.md) 逐条跑通 `AC-01 ~ AC-22` 并修复联调缺陷。
  4. 按 10 分钟演示脚本向 Mentor 现场演示签收，开放给首批约 10 名内网种子用户。
- **Exit Gate（Phase 1 准出）**：
  - 满足 `05` 文档全部 5 条硬门禁，Mentor 签收通过。
