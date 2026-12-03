# ProtoForge · AI 交互原型工作台 Milestone 规划（v0.1 ~ v1.0）

> **文档日期**：2026-12-02  
> **适用范围**：本机 Docker 研发演进 + 公司内网 Linux 生产服务器平滑移植  
> **核心原则**：先把不依赖公司内网的 80% 底座、接口契约、CC 插件可行性与去 AI 味换皮在本机 Docker 跑通；内网专属依赖（AD 域控、内网 Sonnet 网关、真实 NAS、10 并发生产压测）预留标准环境变量与抽象口子，进内网零重构切换。

---

## 一、已锁定的 6 条架构决策

1. **个人独立 Key（BYOK）**：每位用户维护自己的 API Key，服务端 Fernet 对称加密落库（前端仅显示脱敏掩码、永不回显明文）；拉起子进程时通过私有 `env` + 按用户隔离的 `HOME=/data/cc_home/{user_ldap}` 物理隔离。
2. **统一 Linux 服务器部署**：采用 Linux + Docker Compose（PostgreSQL 16 + 应用容器 + 本地 SSD / NAS 挂载卷）集中服务，不做 Windows 免 Docker 绿色包。
3. **企业真实 LDAP**：升级为标准 AD 两步认证（服务账号 Bind → `Search Base/Filter` 查真实 DN → 用户密码二次 Bind），本地开发保留 `AUTH_LDAP_ENABLED=false` Mock 开关。
4. **主力引擎固定为 Claude Code + Claude Sonnet**：容器内安装 `@anthropic-ai/claude-code`，通过无头 `claude -p --output-format stream-json --verbose --resume` 驱动，沿用**多文件拆写 + 后端自动单文件内联打包**防截断策略（容器内保留 DSH Adapter 作为本机联调与备选通道）。
5. **不做多人协作**：保持严格个人工作区隔离，仅共享图元库全员可见可用。
6. **图元库保持简洁**：维持「示意图图片（SHA-256 不可变池）+ 文字规范（用途/交互行为）」形态，取消两段式弹窗确认，采用单段直用 + 留痕展示 + 不对一键剔除重跑。

---

## 二、本机研发 vs 公司内网迁移边界总览

| 阶段 | 🟢 本机（Windows + Docker Desktop Linux）可直接完成 | 🟡 暂做保留 / 留好移植口子（进公司 Linux 内网签收） |
| :--- | :--- | :--- |
| **M2 · 接口冻结与企业基座** | 接口契约冻结（含预留 `profile_id`）；BYOK 加密与按用户独立 `HOME` 隔离；Dockerfile 打入 `@anthropic-ai/claude-code`；**CC 无头模式与 CC 插件/Skill 加载可行性实测**；AD LDAP 两步代码（单测/OpenLDAP 容器验通）；产出 `docker-compose.prod.yml` | 公司真实 AD 域账号登录与关闭 Mock；内网 New API + 真实 Claude Sonnet 全链路签收（若本机临时 Key 不支持 Anthropic 协议，则进内网切 `.env` 实跑） |
| **M3 · 去 AI 味与插件实验** | 前端外壳 CSS Variables 主题抽离与去 AI 味两套皮肤（暗室医疗炭灰 / 工业冷灰白）；后端实验配置包（Profile）与 CC 插件/Skill 挂载切换框架；3~5 个基准用例同屏盲评机制 | 基于公司内网真实 Claude Sonnet 复跑基准用例，按 5 维打分表做最终定档拍板 |
| **M4 · 压测与运维上线** | 10 并发自动化压测脚本、调用/失败率统计接口、`pg_dump` 备份脚本、闲置工作区清理脚本与小并发（3~5 并发）功能演练 | 生产 Linux 宿主机真实 10 并发 Claude Code 压测（CPU/内存峰值）与真实公司 NAS（NFS/SMB）原子落盘验证；内网 HTTPS 域名与 ASR 联调 |

---

## 三、4 阶段 Milestone 详细规划与验收标准

### M1 · 核心闭环与可行性验证（v0.01 —— 已完成）
- **已完成成果**：
  - 基础工作台完整闭环（LDAP 登录、多项目隔离、共享图元库、SSE 实时 Trace、隔离沙箱画布）；
  - Docker 隔离部署（PostgreSQL 16 + FastAPI + 官方无头 CLI）；
  - 多开并发防撞（DB CAS `409 Conflict` + 满额 `429` + SSE `afterSeq` 断线续传）；
  - 多文件模块化拆写防截断 + 后端自动单文件内联打包 + 统一离线 ZIP 导出；
  - 个人 BYOK 加密存库、版本血缘 `parent_version` 与 Web Audio 16kHz WAV 语音输入骨架。

---

### M2 · 接口冻结、企业内网基座与 CC 插件无头验证（v0.1 —— 下一步重点）

#### 核心任务
1. **前后端 REST + SSE 接口契约冻结**
   - 固化用户 BYOK 接口（`/api/user/api-key`）、只读运行时接口（`/api/config/runtime`）、AD LDAP 登录、重试剔除图元接口；
   - **提前预留 M3 实验配置包字段**：在 `POST /api/projects/{id}/runs` 增加可选 `profile_id` 字段并新增 `GET /api/profiles`，确保后续 M3 前端换皮、插件与 Prompt 实验不再改动核心后端接口。
2. **Claude Code 无头封装与 CC 插件/Skill 可行性验证（本机 Docker 优先实测）**
   - 在 Linux `Dockerfile` 中打入 `@anthropic-ai/claude-code`；
   - 探测当前可用网关对 Anthropic `/v1/messages` 协议的支持情况，并校准 `cc_cli.py`（`claude -p --output-format stream-json --verbose --resume`，禁 Bash/联网，仅开放 `Read / Write / Edit / Glob / Grep`）；
   - **专项验证 CC 插件与 Skill 在无头模式下的真实运行能力**：
     - 验证 `--plugin-dir`、项目级 `.claude/skills/`、`CLAUDE.md`、`--mcp-config` 在 `claude -p` 无头模式下能否被正常加载与触发；
     - 验证在按用户物理隔离 `HOME=/data/cc_home/{user_ldap}` 场景下，**公共只读插件目录 + 独立用户会话目录**能否稳定共存、互不串凭证/串会话；
     - 输出《CC 无头插件挂载可行性实测结论》，直接作为 M3 插件选型的输入依据。
3. **按用户隔离 `HOME` 与个人 Key 物理隔离**
   - 落地 `/data/cc_home/{user_ldap}` 目录自动初始化与子进程 `env` 注入，验证两人同时运行（一人填错 Key、一人填对 Key）完全互不干扰且日志/Trace 零明文泄露。
4. **企业 AD LDAP 两步认证与生产编排**
   - 升级 `auth.py` 支持标准 `Search + Bind`（`AUTH_LDAP_SERVER_URI`、`AUTH_LDAP_BIND_DN`、`AUTH_LDAP_USER_SEARCH_BASE`、`AUTH_LDAP_USER_SEARCH_FILTER`），保留本地开发开关；
   - 产出 Linux 生产版 `docker-compose.prod.yml` 与 `.env.prod.example`（含 Nginx HTTPS 与 SSE `proxy_buffering off` 配置模板）。

#### 可见验收标准
- [ ] **契约冻结**：OpenAPI / REST + SSE 接口定稿，含 `profile_id` 扩展位，后续 M3 换肤/换插件无需改后端契约；
- [ ] **CC 与插件验证**：容器内 `claude` 无头命令与 CC 插件/Skill 挂载实测通过，明确无头模式可用的插件加载方式与隔离方案；
- [ ] **BYOK 物理隔离**：两人分别配置各自 Key（一人填错、一人填对），互不影响且全程零明文 Key 泄漏；
- [ ] **LDAP 认证**：本机通过两步 `Search + Bind` 逻辑验证；进公司内网后关闭 Mock、真实域账号直接登录；
- [ ] **真 Sonnet 生成闭环**：真实 Claude Code + Sonnet 跑通复杂医疗界面（如 16:9 磁共振 Exam）V1 生成 + `--resume` 增量改图 V2，离线 ZIP 解压正常打开；
- [ ] **持久化验证**：容器重建后，用户 Key、项目、图元与版本快照 100% 持久保留。

---

### M3 · 风格“去 AI 味”与插件/Skill 实验定档（v0.2 —— 实验定档阶段）

> 在 M2 冻结的接口契约上开展控制变量 A/B 实验，先实测打分、再定档固化。

#### 核心任务
1. **前端外壳“去 AI 味”主题 Token 化（本机可完成）**
   - 抽离全局 CSS Variables 主题 Token，彻底移除“靛紫渐变 / 霓虹发光”等 AI 模板感元素；
   - 实现并对比两套专业外壳皮肤：**暗室医疗炭灰（GE Ethos / 西门子 syngo 风格）** vs **工业冷灰白（Figma 办公评审风格）**，结合开源专业组件库基准定稿最终外壳。
2. **生成效果与 CC 插件 / Skill 实验（Profile A/B 盲评）**
   - 后端实现可切换的 **实验配置包（Profile）**（基于 M2 验证通过的 CC 插件/Skill 挂载方式），横向组合不同的 Design System 规范注入、前端设计插件/Skill 与自检策略；
   - 围绕 **3~5 个固定基准用例**（含 16:9 磁共振 Exam 界面、复杂审批工作台、挂载共享图元、多轮局部改图）在同一项目下分别产出 `V1 / V2 / V3`。

#### 可见验收标准
- [ ] 同一项目下可切换不同 Profile 产出 `V1 / V2 / V3`，并在工作台版本选择器中同屏切换盲评；
- [ ] 完成 5 维打分表定档：**可用性 / 去 AI 味视觉专业度 / 二轮改图精准度 / 图元还原度 / 耗时与 Token 成本**；
- [ ] 选定最终默认外壳主题与默认生成 Profile（进内网后基于真实 Claude Sonnet 复核定档）。

---

### M4 · 压测与全员上线运维（v1.0 —— 正式推广）

#### 核心任务
1. **10 并发真实 Claude Code 压测**
   - 本机先编写自动化并发压测脚本并完成 3~5 并发功能演练；
   - 在公司 Linux 生产宿主机执行 **10 账号同时并发生成** 压测，验证成功率、无串文件、无僵尸子进程，记录宿主机 CPU / 内存峰值与真实 NAS 落盘耗时。
2. **基础运维与可观测性体系**
   - 后端补齐运行指标统计接口（实时并发槽位、每人调用次数、成功率/失败率、平均耗时）；
   - 配置 PostgreSQL 自动定时备份脚本（`pg_dump` + 保留策略）；
   - 配置闲置本地临时工作区定期清理脚本（不触碰 NAS 不可变快照与 DB）与健康检查告警。

#### 可见验收标准
- [ ] 生产 Linux 服务器上 10 账号同时并发生成全部成功落盘，无串文件、无孤儿锁、无僵尸进程；
- [ ] 数据库定时备份、临时目录清理与健康告警就绪，具备长期无人值守稳定运行能力。

---

## 四、平滑移植保障（4 条解耦红线）

1. **引擎解耦**：容器内同时保留 `cc_cli`（生产主力）与 `dsh_cli`（本机联调/兜底），仅通过 `.env` 的 `LLM_DEFAULT_ENGINE` 切换，上层调度、SSE 与打包器零改动。
2. **认证解耦**：`AUTH_LDAP_ENABLED=true` 启用标准 AD 两步 `Search + Bind`，本地开发设为 `false` 自动走 Mock。
3. **存储与隔离解耦**：`STORAGE_WORK_DIR`（本地 SSD）、`STORAGE_NAS_DIR`（共享 NAS）、`CC_HOME_ROOT`（按用户隔离 HOME）全环境变量化，映射关系集中在 `docker-compose.prod.yml`。
4. **插件与 Profile 解耦**：所有 CC 插件与 Design Skill 统一放置在只读挂载目录（如 `/app/plugins`），按 Profile 动态拼装传入，禁止写死在镜像核心业务代码中。
