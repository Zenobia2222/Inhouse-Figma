# 智能交互需求管理平台 — Phase 1 开发 Milestones 与排期

> **版本与状态**：v0.9.1 冻结版（2026-12-02 · 含 Mentor Pivot + 简化决策：BYOK 锁模型 + 单段图元自动直用，取消两段式弹窗确认，全套 6 份文档统一轨道）  
> **开发周期**：5 个工作日（2 人并行：**研发 A 后端+引擎+部署** / **研发 B 前端+沙箱+语音**）  
> **上游规格与设计**：[03-SFS规格](file:///E:/GHK/Code/RequirementPlatform/docs/03-Phase1-SFS软件功能规格说明书.md)（v0.9.1） / [04-DesignSpec](file:///E:/GHK/Code/RequirementPlatform/docs/04-Phase1-DesignSpec.md)（v0.9.1 冻结版）  
> **验收与演进**：[05-Phase1-验收标准与测试清单.md](file:///E:/GHK/Code/RequirementPlatform/docs/05-Phase1-验收标准与测试清单.md)（v0.9.1 冻结版，`AC-01 ~ AC-23`，共 24 项） / [ProtoForge-Milestone规划.md](file:///E:/GHK/Code/RequirementPlatform/docs/ProtoForge-Milestone规划.md)（实际工程演进计划 `v0.1 ~ v1.0`：M1 已完成，M2–M4 进行中）

---

## 一、Milestone 总览（M0 ~ M4）

| 里程碑 | 时间窗口 | 核心目标 | 覆盖 AC |
| :--- | :--- | :--- | :--- |
| **M0** | **Day 1 上午（0.5 天）** | 跑通 Claude CLI（锁 Sonnet + `--plugin-dir` + `cc_home`）与 ASR 实验（回填白名单升 `v1.0`）+ 搭建单仓脚手架 | 实验验证 + 文档转 `v1.0` |
| **M1** | **Day 1 下午 – Day 2（1.5 天）** | 打通 LDAP 鉴权、BYOK 加密托管、Workspace 持久化、共享图元库与默认折叠素材区 | `AC-01 ~ AC-07` |
| **M2** | **Day 3（1 天）** | 打通单段图元自动直用、消息留痕与剔除重跑、并发上限 10/`429`、`parent_version` 与 SSE | `AC-08 ~ AC-11`, `AC-15 ~ AC-18a/18b`, `AC-22`, `AC-23` |
| **M3** | **Day 4（1 天）** | 联调预览内联、统一 ZIP 导出、16kHz WAV 语音输入与 BYOK 跨端/隔离验证 | `AC-12 ~ AC-14`, `AC-19 ~ AC-21` |
| **M4** | **Day 5（1 天）** | Docker Compose 生产部署（Linux+PG+NAS+Nginx HTTPS）与全量验收签收 | `AC-01 ~ AC-23` 全过 |

---

## 二、逐里程碑任务拆解与 Exit Gate

### M0（Day 1 上午 · 0.5 天）：引擎与插件实验 + 单仓脚手架
- **研发 A（后端 + 引擎）**：
  1. **30 分钟实验**：在内网 Linux 容器内验证 `claude -p --model $LOCKED_MODEL_ID --plugin-dir ... --output-format stream-json --verbose` 连 New API 网关，测试按用户隔离 `HOME=/data/cc_home/{user_ldap}` 与【待定】工具白名单假设（禁 `Bash` / 联网，开放 `Read,Write,Edit,Glob,Grep`），记录真实工具调用序列、Vision 看图表现及耗时，**将确立的白名单回填 `04` 4.1 节与 `.env`（`AGENT_ALLOWED_TOOLS`）并同步全套文档升 `v1.0`**。
  2. Curl 验证内网 ASR `/ready` 与 `paraformer-large-asr-zh` 一次性 WAV 转写。
  3. 初始化 `backend/` FastAPI 骨架、`database.py`（SQLAlchemy 2.0 适配 SQLite WAL / PG）、7 张 ORM 表建表（含 `user_settings`）与 `.env.example`（含 `KEY_ENCRYPTION_SECRET` 与 `LOCKED_MODEL_ID`）。
- **研发 B（前端）**：
  1. 初始化 `frontend/` React + Vite + TS 骨架，配置本地 dev proxy 到后端。
  2. 从 [智能交互需求管理平台 v0.0.5.html](file:///E:/GHK/Code/RequirementPlatform/assets/智能交互需求管理平台%20v0.0.5.html) 提取并改造 `PreviewRuntime` 为 `PreviewCanvas.tsx`（去掉 3 档固定视口缩放，改为 100% 自适应窗口）。
- **Exit Gate（可运行标准）**：
  - 命令行成功用锁定 Sonnet + `--plugin-dir` 跑出 1 个无外链 HTML 并拿到 NDJSON 工具流；实测确定的 `AGENT_ALLOWED_TOOLS` 已回填 `04` 4.1 节，6 份文档同步升至 `v1.0`；
  - `backend` 与 `frontend` 本地同时启动，SQLite 自动建好 7 张表。

---

### M1（Day 1 下午 – Day 2 · 1.5 天）：LDAP 认证、BYOK 托管、Workspace 与图元库
- **研发 A（后端）**：
  1. 实现 AD LDAP（两步 Search + Bind）登录/登出与 HS256 JWT `HttpOnly` Cookie 中间件（含 `AUTH_LDAP_ENABLED=false` 开发开关）。
  2. 实现 `user_settings` 用户级 Fernet 加密 BYOK 接口（`GET/PUT/DELETE /api/user/api-key` 仅返掩码、禁跨用户访问）+ `GET /api/config/runtime`（只读 `LOCKED_MODEL_ID`）。
  3. 实现 `projects` CRUD + 路径穿越防护（UUID + `path.resolve`）+ DB CAS 互斥锁 `is_running` 删改拦截（`409`）。
  4. 实现 `elements` CRUD + 6 个预置只读图元种子初始化 + SHA-256 图片落 NAS/本地存储 + 仅创建人改删鉴权。
- **研发 B（前端）**：
  1. 实现登录页（`LoginPage.tsx`）与未登录跳转；右上角 `ApiKeyModal.tsx`（仅显示掩码 + 锁定 Claude Sonnet 徽标，无模型切换）。
  2. 实现响应式双栏 + 可折叠项目侧栏（`ProjectSidebar.tsx`）+ 鼠标拖拽分栏手柄。
  3. 实现默认紧凑/折叠图元区与管理抽屉（`ElementLibraryModal.tsx`：搜索、新建/编辑、可展开手动勾选、发送自动清空）。
- **Exit Gate（覆盖 `AC-01 ~ AC-07`）**：
  - 用真实公司 LDAP 账号登录，配置 BYOK 掩码、新建项目、上传图元并验证跨用户改删返回 `403`。

---

### M2（Day 3 · 1 天）：单段图元直用、风格插件、离线校验与 SSE 闭环
- **研发 A（后端）**：
  1. 实现单段直线图元匹配器与快照（未手选且 `auto_match_elements=true` 时自动匹配写入 `.context/elements/`，结果快照记入 `element_snapshots_json`；支持 `POST /api/runs/{id}/retry` 传 `exclude_element_ids` 剔除重跑；未配 Key 返回 `400 API_KEY_REQUIRED`；手选覆盖自动匹配）。
  2. 实现 `BaseAgentRunner` + `ClaudeCodeCLIRunner`（按用户解密注入 BYOK Key、隔离 `HOME=/data/cc_home/{user_ldap}`、锁定 `--model $LOCKED_MODEL_ID`、读取 `profiles.py` 并传 `--plugin-dir` 挂载 `plugins/<profile_id>`、`1 轮上文 : 1 个结果`、固定 `./assets/{sha256}.{ext}` 引用约定）。
  3. 实现全局并发上限 `MAX_CONCURRENT_RUNS=10`（超限快速返回 `429 TOO_MANY_REQUESTS`）、可配硬超时强杀、`lifespan` 启动清理 `running`/`validating` 僵尸任务。
  4. 实现多文件自动内联打包 + `html5lib` 语法与外链标签拦截校验器、`.tmp+fsync+rename` 原子提交至 NAS（`parent_version` 血缘）、`run_events` 持久化（脱敏过滤）+ SSE 补推 + `cancel` / `retry` / `error-report`。
- **研发 B（前端）**：
  1. 对话流实现所用图元缩略图与来源留痕（标明 `auto_matched`，支持勾选剔除一键重跑）。
  2. 对话流实现结果卡片绑定（`Vn · 基于 Vk`）、点击卡片即时 Focus 并切换画布（纯前端临时态，下轮自动带该 `base_version`）。
  3. 实现 4 类标准 Trace 折叠卡片（`thinking / read / edit / validate` + 耗时）与 SSE `afterSeq` 刷新断线自动续接。
  4. 实现失败卡片“人话”提示、一键重试、脱敏报错下载、未配 Key 引导弹窗、风格包选择器（`GET /api/profiles`）与 `429` 并发提示。
- **Exit Gate（覆盖 `AC-08 ~ AC-11`, `AC-15 ~ AC-18a/18b`, `AC-22`, `AC-23`）**：
  - 未手选发需求自动匹配图元直出 `V1` 并在消息留痕，剔除任一图元可基于原基线一键重跑；关闭自动匹配或无匹配词直接纯代码产出；点击 `V1` Focus 改出 `V3（基于 V1）`；触发超时/重启/`429` 均符合 `result_version=NULL` 与不挂起约束。

---

### M3（Day 4 · 1 天）：预览内联、统一 ZIP、16kHz 语音与 BYOK 跨端安全验证
- **研发 A（后端）**：
  1. 实现 `GET .../preview`（扫描 `./assets/{sha256}.{ext}` 按 Hash 读共享图元转为 Base64 临时内联）。
  2. 实现 `GET .../export` 统一 ZIP 打包（含带断网 CSP 的 `index.html` + `assets/` 下引用图片，不套 `srcdoc` 壳）。
  3. 实现 `POST /api/asr/transcribe`（转发内网 ASR `paraformer-large-asr-zh`，内存处理不落盘）并联合验证 `user_settings` 跨终端复用与跨用户密钥隔离。
- **研发 B（前端）**：
  1. 实现 `VoiceRecorder.tsx`（Web Audio API 浏览器端直出 **16kHz 单声道 PCM16 WAV**，≤ 60s/10MB，识别文字追加进输入框，异常友好提示）。
  2. 联调预览图元不裂图、重置试玩、全屏演示与「导出离线包（ZIP）」，并回归 `ApiKeyModal.tsx` 换终端登录掩码显示与未配 Key 拦截引导。
- **Exit Gate（覆盖 `AC-12 ~ AC-14`, `AC-19 ~ AC-21`）**：
  - 导出的 ZIP 拷贝到断网电脑解压双击 `index.html`，自适应窗口且图元图片清晰显示；`localhost` 录音转写追加文本正常；BYOK 密钥跨端可用且无模型切换入口。

---

### M4（Day 5 · 1 天）：Docker Compose 生产部署与全量签收
- **研发 A + 研发 B**：
  1. 编写 `deploy/Dockerfile`（Python 3.11 + Node 20 + Claude CLI）、`deploy/docker-compose.yml` 与 `deploy/nginx.conf`（HTTPS 终结 + SSE `proxy_buffering off`）。
  2. 部署至公司单台 Linux 宿主机，挂载宿主机 PG、`/data/work` 与公司 NAS `/mnt/nas/req-platform/`，验证真实内网 HTTPS 下语音录音与全链路运行。
  3. 对照 [05-Phase1-验收标准与测试清单.md](file:///E:/GHK/Code/RequirementPlatform/docs/05-Phase1-验收标准与测试清单.md) 逐条跑通 `AC-01 ~ AC-23`（共 24 项）并修复联调缺陷。
  4. 按 10 分钟演示脚本向 Mentor 现场演示签收，开放给首批约 10 名内网种子用户。
- **Exit Gate（Phase 1 准出）**：
  - 满足 `05` 文档全部 5 条硬门禁，Mentor 签收通过。
