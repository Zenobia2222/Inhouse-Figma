# AI 交互原型工作台（ProtoForge · 智能交互需求管理平台）Design Specification（v1.0）

> **版本与状态**：`v1.0`（2026-12-03 · 工程实测固化 + 完整数据库字典版）  
> **版本演进**：`v0.9.1`（初始架构冻结：BYOK 锁模型 + 单段图元直用 + AD 两步认证） → **`v1.0`**（固化容器内 `cc_cli` 白名单与协议路由、M3 四外壳五配色双维风格体系、三环境配置与离线镜像交付矩阵、单一根目录 `.env` 与 L1/L2/L3 配置分层，彻底裁剪 `DSH` 与 `model_configs` 旧多模型体系，对照 [models.py](file:///E:/GHK/Code/RequirementPlatform/backend/app/models.py) 锁定 **6 张核心表**完整字段字典）。  
> **上游需求与规格**：[01-Phase1-云文档审阅版.md](file:///E:/GHK/Code/RequirementPlatform/docs/01-Phase1-云文档审阅版.md)（v0.9.1） / [02-Phase1-详细UserStory.md](file:///E:/GHK/Code/RequirementPlatform/docs/02-Phase1-详细UserStory.md)（v0.9.1） / [03-Phase1-SFS软件功能规格说明书.md](file:///E:/GHK/Code/RequirementPlatform/docs/03-Phase1-SFS软件功能规格说明书.md)（v0.9.1，承接 `PF-001 ~ PF-005`）  
> **下游验收与排期**：[05-Phase1-验收标准与测试清单.md](file:///E:/GHK/Code/RequirementPlatform/docs/05-Phase1-验收标准与测试清单.md)（v0.9.1，`AC-01 ~ AC-23`） / [06-Phase1-Milestones与开发排期.md](file:///E:/GHK/Code/RequirementPlatform/docs/06-Phase1-Milestones与开发排期.md)（v0.9.1） / [ProtoForge-Milestone规划.md](file:///E:/GHK/Code/RequirementPlatform/docs/ProtoForge-Milestone规划.md)（v0.1 ~ v1.0）  
> **职责定位**：作为研发、测试、DBA 与运维的权威设计基线，定义三环境拓扑、L1/L2/L3 配置分层（根目录单一 `.env`）、SQLAlchemy **6 张核心表**完整字典、NAS/SSD/个人 `cc_home` 隔离存储、**唯一锁定 Claude Code CLI + Claude Sonnet** 固化参数、M3 双维风格体系及 REST/SSE 契约。

---

> **设计图表导航（评审速查）**
>
> | 视图类型 | 对应章节 / 位置 | 核心说明 |
> | :--- | :--- | :--- |
> | **实际文件结构** | [1.2 节](file:///E:/GHK/Code/RequirementPlatform/docs/04-Phase1-DesignSpec.md#L57) & [3.1 节](file:///E:/GHK/Code/RequirementPlatform/docs/04-Phase1-DesignSpec.md#L399) | Monorepo 源码结构 + SSD 运行时工作区 / `cc_home` / NAS 持久化目录布局 |
> | **系统架构图** | [1.3 节](file:///E:/GHK/Code/RequirementPlatform/docs/04-Phase1-DesignSpec.md#L104) | 浏览器端（4 套外壳架构）/ FastAPI 单容器 / SSD + NAS + Plugins + AD + New API + ASR |
> | **三环境与交付矩阵** | [1.1 节](file:///E:/GHK/Code/RequirementPlatform/docs/04-Phase1-DesignSpec.md#L25) & [1.4 节](file:///E:/GHK/Code/RequirementPlatform/docs/04-Phase1-DesignSpec.md#L168) | 本地 Coding / Debian 12 裸机验收 / 生产 Docker Compose 三环境配置与离线交付 |
> | **数据库 ER 图与 6 表字典** | [2.0–2.6 节](file:///E:/GHK/Code/RequirementPlatform/docs/04-Phase1-DesignSpec.md#L185) | `projects` / `project_versions` / `runs` / `run_events` / `elements` / `user_settings` |
> | **端到端数据流图** | [3.3 节](file:///E:/GHK/Code/RequirementPlatform/docs/04-Phase1-DesignSpec.md#L447) | BYOK 加密密钥流、图元 `./assets/{sha256}` 复用流、SSD→NAS 原子落盘与预览/ZIP 分流 |
> | **流程图、时序图与风格体系** | [4.1 节](file:///E:/GHK/Code/RequirementPlatform/docs/04-Phase1-DesignSpec.md#L487) & [4.5 节](file:///E:/GHK/Code/RequirementPlatform/docs/04-Phase1-DesignSpec.md#L638) | 任务状态机 + [时序图](file:///E:/GHK/Code/RequirementPlatform/docs/04-Phase1-DesignSpec.md#L504) + CLI 固化参数 + M3 双维风格实验 |
> | **业务主流程图** | [01-Phase1-云文档审阅版.md（Figure 1）](file:///E:/GHK/Code/RequirementPlatform/docs/01-Phase1-云文档审阅版.md#L29-L41) | 登录 → 图元库 → 对话生成 → 沙箱预览 → ZIP 导出端到端业务闭环 |

## 1. 技术栈定型、三环境矩阵与配置分层

### 1.1 技术栈定型与三环境矩阵

#### 技术栈与锁定边界

| 层级 | 运行方案 | 工程规范与已固化约束 |
| :--- | :--- | :--- |
| **仓库与配置** | 单仓 Monorepo（`backend/` + `frontend/` + `plugins/` + `deploy/` + `ops/`） | **禁止仓库内保留 `start.sh` / `start.ps1` 启动脚本**；**唯一配置源为仓库根目录 `.env`**（支持 `ENV_FILE=.env.dev` / `.env.prod`，废除 `backend/.env`） |
| **前端核心** | **React 18** + TypeScript + Vite 6 + Tailwind CSS v4 + Lucide Icons | **100% 语义 CSS Token（`--pf-*`）**；4 套 `ShellLayout` × 5 套 `ShellTheme` 实时切换；沙箱 `iframe sandbox="allow-scripts allow-forms"` |
| **后端框架** | **FastAPI**（Python 3.12，`asyncio` 进程内单 worker 调度） | `uv` 管理 Py 3.12 环境；Node 22/24 仅作前端构建与 `claude` CLI 运行底座；`pathlib.Path` 跨平台 |
| **AI 引擎（唯一锁定）** | **`cc_cli`（`@anthropic-ai/claude-code` + 锁定 Claude Sonnet）** | **彻底移除 DSH 引擎及切模型配置表**；协议走 Anthropic `/v1/messages`（自动剥离网关末尾 `/v1`）；工具白名单固定 `Read,Write,Edit,Glob,Grep` |
| **数据库与存储** | **SQLAlchemy 2.0**（SQLite WAL / PostgreSQL 16 自动无损迁移） + SSD 工作区 + NAS 共享挂载 | 本地 SSD 跑盘（`/data/work` + 个人 `cc_home/{uid}`）→ `validator.py` 内联打包 → `.tmp + fsync + rename` 原子写 NAS（`/mnt/nas/req-platform`） |
| **认证与语音** | AD LDAP 两步 `Search + Bind` / Mock 开关 + `HttpOnly` JWT + 内网 ASR | 浏览器 Web Audio 零 ffmpeg 直出 **16kHz PCM16 WAV** 内存转写即毁 |

#### 三环境部署矩阵（脱敏规范：真实域/账号/路径仅存各自 `.env.*`）

| 维度 | ① 本地 Coding（Windows） | ② 开发验收（Debian 12 裸机 Linux） | ③ 生产部署（Linux · Docker Compose） |
| :--- | :--- | :--- | :--- |
| **启动方式** | `uvicorn` 或根目录 [docker-compose.yml](file:///E:/GHK/Code/RequirementPlatform/docker-compose.yml) | 裸机 `uv`（Py 3.12）+ `nvm`（Node 22）+ `uvicorn --reload` | [deploy/docker-compose.prod.yml](file:///E:/GHK/Code/RequirementPlatform/deploy/docker-compose.prod.yml)（`app + postgres + nginx`） |
| **环境变量文件** | 根目录 `.env` / `.env.dev`（参考 [.env.example](file:///E:/GHK/Code/RequirementPlatform/.env.example)） | 根目录 `.env.dev`（`ENV_FILE=.env.dev`，参考 [.env.dev.example](file:///E:/GHK/Code/RequirementPlatform/.env.dev.example)） | 根目录 `.env.prod`（`--env-file .env.prod`，参考 [.env.prod.example](file:///E:/GHK/Code/RequirementPlatform/.env.prod.example)） |
| **数据库** | 本地 SSD SQLite WAL 或 Docker PG | 本机 PostgreSQL（独立库 `protoforge`） | 同机 Docker PostgreSQL 16 + `ops/backup_pg.sh` 定时备份 |
| **存储与 NAS** | `./backend/local_ssd_data` & `nas_storage` | 本机 SSD 工作区 + CIFS NAS 挂载（`<cifs-nas-mount>/<subpath>`，应用层路径隔离） | 宿主机 SSD `/data/protoforge/{work,cc_home}` + `/mnt/nas/req-platform` |
| **认证与 HTTPS** | `AUTH_LDAP_ENABLED=false`（Mock 登录） | **真实企业 AD LDAP `Search + Bind`（✅ 已验通）**，HTTP 联调 | **强制 AD LDAP** + **Nginx HTTPS** + `COOKIE_SECURE=true` |
| **Claude CLI 与 BYOK** | 个人测试网关 + `LOCKED_MODEL_ID=claude-sonnet-4-6` | **`nvm` 全局安装 `@anthropic-ai/claude-code` 且 `PATH` 置顶**（避免误用 `~/.local/bin/claude`） | 容器内置 `@anthropic-ai/claude-code` + 内网网关 + 强制个人 BYOK（`SEED_DEMO_BYOK_USER=""`） |

#### L1 / L2 / L3 配置归属矩阵（允许用户配什么 vs 平台锁定什么）

| 层级 | 归属与唯一存储 | 配置项 | 前端可改？ |
| :--- | :--- | :--- | :---: |
| **L1 · 平台强锁定（运维管）** | **根目录 `.env.*`（单一真相源，无 DB 冗余表）** | 引擎（`cc_cli`）、模型（`LOCKED_MODEL_ID=claude-sonnet-4-6`）、网关 `LLM_GATEWAY_BASE_URL`、工具白名单、并发/超时阈值、LDAP/NAS/ASR 配置 | ❌ **只读展示**（`GET /api/config/runtime`） |
| **L2 · 个人凭据（BYOK）** | `user_settings` 表（按 `user_ldap` Fernet 加密隔离） | **个人 API Key**（仅此 1 项，前端只展示 `sk-****1234` 掩码，永不回显明文） | ✅ **仅配自己的 Key** |
| **L3 · 设计偏好（会话态）** | 浏览器 `localStorage` / Turn 请求参数 | 前端外壳 × 配色（4 × 5）、生成规范包（`profile_id`）、本轮图元点选/留痕剔除重跑 | ✅ **自由切换** |

### 1.2 单仓 Monorepo 目录结构

```text
RequirementPlatform/
├── backend/
│   ├── app/
│   │   ├── main.py              # FastAPI 入口 + lifespan 僵尸任务清理 + 全量 REST/SSE/Ops 路由
│   │   ├── config.py            # Pydantic Settings（统一读取根目录 .env / ENV_FILE，锁定 cc_cli + Sonnet）
│   │   ├── crypto.py            # Fernet 对称加密 & API Key 脱敏掩码（user_settings）
│   │   ├── database.py          # Async SQLAlchemy 2.0 Engine / Session（SQLite WAL & PG 兼容 + 自动列迁移）
│   │   ├── models.py            # 6 张核心 ORM 表（见第 2 章完整字段字典）
│   │   ├── schemas.py           # Pydantic 请求/响应契约（含 RunCreate / RunRetryRequest / OpsMetricsOut）
│   │   ├── auth.py              # AD 两步 Search+Bind / Mock 开关 / HttpOnly JWT Cookie
│   │   ├── profiles.py          # 后端生成规范预设包加载器（读取 plugins/<profile_id>/skills/**/SKILL.md）
│   │   ├── seed_elements.py     # 6 个预置只读图元种子初始化
│   │   ├── storage.py           # 本地 SSD /data/work 与 NAS .tmp+rename 原子写入、.context 快照
│   │   ├── validator.py         # html5lib + 无外链校验 + 多文件自动内联打包 + 预览 Base64 + 统一 ZIP
│   │   ├── sanitizer.py         # 密钥/Cookie/宿主机路径脱敏器
│   │   ├── run_manager.py       # 单项目 CAS 锁、10 并发/429、单段图元自动匹配、cc_home 隔离、SSE
│   │   └── runners/             # base.py / cc_cli.py（唯一锁定 Claude Code CLI）
│   ├── tests/test_mvp_suite.py  # 自动化测试套件
│   └── requirements.txt
├── frontend/src/
│   ├── api.ts / App.tsx / types.ts / index.css / themes.ts
│   └── components/
│       ├── LoginPage.tsx / TopBar.tsx / StudioRailAndNav.tsx
│       ├── PreviewCanvas.tsx      # iframe sandbox="allow-scripts allow-forms" + 工具栏 + 导出 ZIP
│       ├── ChatTracePane.tsx      # 对话流 + 所用图元留痕(一键剔除重跑) + Focus 结果卡 + TraceCard.tsx
│       ├── ElementLibraryModal.tsx# 图元库管理 & 可折叠手动点选区（发送自动清空）
│       ├── VoiceRecorder.tsx      # Web Audio 16kHz 单声道 WAV 录制追加回填
│       ├── ApiKeyModal.tsx        # 个人 BYOK 加密配置（仅显示掩码）+ 锁定模型说明
│       └── ImportHtmlModal.tsx    # 导入既有离线 HTML 为 V1
├── plugins/                     # 只读 CC Plugin 目录（按 --plugin-dir 挂载）
│   ├── clinical-dark/           # 暗室医疗炭灰（syngo / Ethos 风）
│   ├── industrial-light/        # 工业冷灰白（Figma 评审风）
│   └── standard-balanced/       # 标准企业基准对照包
├── deploy/
│   ├── docker-compose.prod.yml  # 生产 Compose（app + postgres + nginx，挂载 SSD/cc_home/NAS/plugins）
│   └── nginx.conf               # 统一 HTTPS 终结、SSE proxy_buffering off
├── ops/
│   ├── backup_pg.sh             # PostgreSQL 定时备份
│   ├── cleanup_stale_workdirs.sh# 闲置本地临时工作区清理
│   └── stress_test_concurrent.py# 10 并发自动化压测脚本
├── docs/                        # 全套设计规范、用户故事、SFS、验收清单与 Milestone 规划
└── Dockerfile / docker-compose.yml / .env.example / .env.dev.example / .env.prod.example / .gitignore
```

### 1.3 系统架构与并发/重启兜底设计（`PF-002, PF-004`）

```mermaid
flowchart TD
    subgraph Client["浏览器端（React 18 + Tailwind v4 · Nginx HTTPS）"]
        UI["4 套可切换工作台外壳\n100% 语义 Token + 图元留痕剔除重跑 + Focus 结果卡"]
        Voice["Web Audio 16kHz WAV\n≤60s / ≤10MB 追加回填"]
        Preview["隔离沙箱预览器\nsandbox=allow-scripts allow-forms"]
        SSEClient["SSE 客户端\nafterSeq 断线补推 + 4 形态 Trace 卡片"]
    end

    subgraph Backend["FastAPI 单容器（Python 3.12 + Node 24 CLI 底座）"]
        Auth["Auth & BYOK 服务\nAD Search+Bind / UserSettings Fernet 加密"]
        WS["Workspace & Version 服务\n.tmp+rename 原子落盘"]
        Elem["Shared Elements 服务\nSHA-256 Blob + 软删除"]
        TaskMgr["Task 协调与单段直出\nCAS 锁 + 10 并发/429 + 自动匹配 + lifespan 清理"]
        ExportSvc["多文件内联 & 统一 ZIP 打包\nBase64 内联 + ./assets/ 打包"]
        ASRProxy["ASR 代理\n直传 WAV 内存转写即毁"]
        Streamer["SSE Streamer\nrun_events 补推与实时流"]
        Ops["运维观测\nGET /api/ops/metrics"]
    end

    subgraph Infra["宿主机本地 SSD + 共享 NAS + 内网服务"]
        LDAP["公司 AD LDAP"]
        DB["PostgreSQL 16\n开发兼容: SQLite WAL"]
        WorkDir["宿主机 SSD 工作区 & HOME\n/data/work/{uid}/{pid}/ & /data/cc_home/{uid}/"]
        NAS["共享 NAS 挂载\n/mnt/nas/req-platform/"]
        Plugins["只读 CC 插件库\n/app/plugins/{profile_id}"]
        Runner["Claude Code CLI 2.1.334\n--tools/--allowedTools + --plugin-dir + --resume"]
        GW["内网 New API 网关\nAnthropic /v1/messages 兼容"]
        ASR["内网 ASR 服务\n/v1/audio/transcriptions"]
    end

    UI --> Auth
    UI --> WS
    UI --> Elem
    UI --> TaskMgr
    Voice --> ASRProxy
    Preview --> ExportSvc
    SSEClient --> Streamer

    Auth --> LDAP
    Auth --> DB
    ASRProxy --> ASR
    WS --> DB
    WS --> NAS
    Elem --> DB
    Elem --> NAS
    Ops --> DB
    TaskMgr --> DB
    TaskMgr --> WorkDir
    TaskMgr --> NAS
    TaskMgr --> Runner
    Plugins --> Runner
    Runner --> GW
    TaskMgr --> Streamer
    Streamer --> DB
```

- **进程内并发与重启兜底（Gate 4 · 单段直线化）**：
  - **非阻塞并发控制**：`projects.is_running`（DB 原子 CAS 锁）+ 全局并发上限 `MAX_CONCURRENT_RUNS=10`（非阻塞槽位控制；达到上限时新请求直接快速返回 `429 TOO_MANY_REQUESTS` 提示“当前并发请求过多，请稍后重试”，不排队、不挂起 HTTP 连接、不占版本号）。
  - **单段图元直用与个人 `cc_home` 隔离**：未手选图元且 `auto_match_elements=True` 时，提交即自动检索匹配并按需快照至 `.context/elements/` 直入 `running`；每个用户的 `Claude Code` 子进程固定使用私有 `HOME=/data/cc_home/{user_ldap}` 与解密 BYOK 密钥，多人并行互不串凭证/串会话。
  - **服务重启僵尸任务清理**：FastAPI `lifespan` 启动时扫描 `runs.status IN ('running', 'validating')` 的残留任务，统一标为 `failed`（`error_code = 'SERVER_RESTARTED'`，提示“服务重启导致中断，已自动保留上一版”）、写入终止事件、释放 `projects.is_running = False` 并用基线版本还原本地工作区。

### 1.4 生产部署拓扑与纯内网离线交付路径

| 目标服务器网络条件 | 推荐交付方式 | 操作步骤 |
| :--- | :--- | :--- |
| **有外网 / 内网有 Harbor + npm + PyPI 代理** | 源码包重建（排除 `.env` 与本地数据卷） | 解压代码 → 参照 `.env.prod.example` 补齐根目录 `.env.prod` → 执行 `docker compose --env-file .env.prod -f deploy/docker-compose.prod.yml up -d --build` |
| **纯断网内网 Linux 服务器（推荐生产方式）** | 离线镜像包交付（`docker save` / `docker load`） | 有网机构建最新镜像 → `docker save` 导出 `protoforge-app:v0.2` + `postgres:16-alpine` + `nginx:1.27-alpine` → 拷入内网 `docker load` → 配置根目录 `.env.prod` 与挂载 `/data/protoforge/work`、`/data/protoforge/cc_home`、`/mnt/nas/req-platform` → `docker compose --env-file .env.prod -f deploy/docker-compose.prod.yml up -d` |

---

## 2. 数据库详细设计（SQLAlchemy 2.0 · PostgreSQL 16 / SQLite WAL 统一适配）

**全局建表规范**：
- 业务表主键统一采用带语义前缀的 `String(40)`（`prj_` / `ver_` / `elm_` / `run_` + 16 位十六进制 UUID），兼作目录名且避免 URL 与日志混淆实体；仅高频流式事件表 `run_events` 采用自增整型主键 `Integer` 以降低索引体积。
- 时间戳统一使用带时区的 UTC `DateTime(timezone=True)`（`datetime.now(timezone.utc)`）。
- JSON 数组/对象字段统一使用 `Text` 存标准 JSON 字符串（避免 SQLite 与 PostgreSQL 方言差异）。
- 启动时 [database.py](file:///E:/GHK/Code/RequirementPlatform/backend/app/database.py) 自动执行幂等建表与非破坏性列补齐迁移（SQLite 自动开启 `PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA busy_timeout=15000; PRAGMA foreign_keys=ON;`）。

### 2.0 实体关系图（ER Diagram）

```mermaid
erDiagram
    user_settings ||--o{ projects : "owner_ldap 归属"
    user_settings ||--o{ runs : "user_ldap 发起"
    projects ||--o{ project_versions : "ON DELETE CASCADE 1:N"
    projects ||--o{ runs : "CASCADE 1:N"
    runs ||--o{ run_events : "ON DELETE CASCADE 1:N"
    runs |o--o| project_versions : "成功产出 run_id"
    elements }o--o{ runs : "element_ids 逻辑引用"

    projects {
        string id PK "prj_*"
        string owner_ldap "INDEX"
        string name
        string session_id "nullable"
        int current_version
        int baseline_version
        text pending_revert_note "nullable"
        boolean is_running
        string active_run_id "nullable"
        datetime created_at
        datetime updated_at
    }
    project_versions {
        string id PK "ver_*"
        string project_id FK "INDEX, UK1"
        int version_num "UK1"
        int parent_version
        string nas_path
        text referenced_hashes
        string run_id "nullable"
        string prompt_summary
        datetime created_at
    }
    runs {
        string id PK "run_*"
        string project_id FK "INDEX"
        string user_ldap "INDEX"
        text prompt
        text element_ids
        text element_snapshots_json
        int baseline_version
        int result_version "nullable"
        string status "INDEX"
        string error_code "nullable"
        text error_message_safe "nullable"
        text error_detail_safe "nullable"
        datetime created_at
        datetime finished_at "nullable"
    }
    run_events {
        int id PK "AUTOINCREMENT"
        string run_id FK "UK1, IX1"
        int seq "UK1, IX1"
        string card_type
        text payload_json
        datetime created_at
    }
    elements {
        string id PK "elm_*"
        string name
        string category
        text purpose
        text behavior
        text description
        string image_hash "INDEX"
        string nas_image_path
        string creator_ldap "INDEX"
        int version
        boolean is_deleted "INDEX"
        boolean is_preset
        datetime created_at
        datetime updated_at
    }
    user_settings {
        string user_ldap PK
        text api_key_encrypted
        string api_key_masked
        datetime updated_at
    }
```

### 2.1 表 1：`projects`（个人项目空间与并发互斥锁表）

**表的定位与核心职责**：
- 严格按 `owner_ldap` 实现个人工作区隔离（所有项目 CRUD 接口均强制校验 `project.owner_ldap == current_user`），不做多人协同编辑。
- 同时承担**项目级并发防撞互斥锁**（`is_running` + `active_run_id`）和**版本/会话状态指针**（`current_version`、`baseline_version`、`session_id`）的核心职责。
- 删除项目时通过外键 `ON DELETE CASCADE` 自动级联清理其下所有 `project_versions`、`runs` 与 `run_events` 记录。

| 字段名 | 类型 | 约束 / 索引 / 默认值 | 字段详细作用与业务说明 |
| :--- | :--- | :--- | :--- |
| `id` | `String(40)` | `PK`, 默认 `prj_<16位hex>` | 项目全局唯一标识，同时用作 SSD 工作区目录名（`/data/work/{owner_ldap}/{id}/`）与 NAS 快照目录名。 |
| `owner_ldap` | `String(64)` | `NOT NULL`, `INDEX` | 项目归属人的 LDAP 域账号（如 `zhangsan`），用于个人项目列表过滤与严格越权校验。 |
| `name` | `String(120)` | `NOT NULL` | 项目展示名称（API 层校验 1–80 字符），支持随时重命名而不影响底层目录路径。 |
| `session_id` | `String(80)` | `NULL` | 持久化保存 Claude Code 的多轮对话会话 UUID；后续增量改图时传入 `--resume <session_id>` 延续上下文，减少重复读文件与 Token 消耗。 |
| `current_version` | `Integer` | `NOT NULL`, `DEFAULT 0` | 项目最新成功落盘的版本号（即业务口径 `active_version`，`0` 表示尚未生成任何版本，草稿态）；每次校验通过原子写 NAS 后单调加 1。 |
| `baseline_version` | `Integer` | `NOT NULL`, `DEFAULT 0` | 当前项目默认迭代基线版本号 `Vk`。正常生成后自动同步为 `current_version`；当用户手动将历史版本“设为基线”或前端 Focus 切版本提交新 Turn（显式传 `base_version`）时使用（刷新页面默认回显 `current_version`）。 |
| `pending_revert_note` | `Text` | `NULL` | 回滚基线锚定提示语。当用户把基线切回历史版本 `Vk` 时写入说明，下一次提交生成时自动注入 Prompt 告知 Agent“已回滚至 `Vk`，请基于当前磁盘代码继续修改”，消费后清空。 |
| `is_running` | `Boolean` | `NOT NULL`, `DEFAULT False` | **项目级 CAS 防撞互斥锁**。提交新生成任务时通过原子条件更新抢占为 `True`，运行期间禁止同项目并发提交（返回 `409 PROJECT_BUSY`）与删除项目；任务结束/取消/超时/服务重启清理时释放为 `False`。 |
| `active_run_id` | `String(40)` | `NULL` | 当前正在运行中的 `runs.id`（空闲时为 `NULL`）。前端刷新页面加载项目时据此自动恢复 SSE 流连接并按 `afterSeq` 补推进度。 |
| `created_at` | `DateTime(tz)` | `NOT NULL`, 默认 UTC | 项目创建时间。 |
| `updated_at` | `DateTime(tz)` | `NOT NULL`, 自动更新 UTC | 项目最近活跃时间（新建、改名、生成新版本或切基线时刷新），用于左侧项目列表按最近使用倒序排列。 |

### 2.2 表 2：`project_versions`（Append-Only 不可变版本快照与血缘表）

**表的定位与核心职责**：
- 采用 **Append-Only（只追加不覆盖）** 策略，记录项目每一次成功通过校验并落盘 NAS 的原型快照（包括 AI 生成与手工导入的 HTML）。
- 通过 `parent_version` 完整保留**版本血缘关系**（如 `V3` 基于 `V1` 迭代而来），支撑前端版本血缘标签（`V3 ← V1`）与多版本同屏盲评。
- 失败、超时、取消的运行轮次**绝不写入本表**，保证版本号连续、干净、可随时安全回退。

**索引与约束**：
- 联合唯一约束 `uq_project_version_num (project_id, version_num)`：数据库层面兜底防止同一项目产生重复版本号。
- 外键 `project_id -> projects.id ON DELETE CASCADE`（带索引）。

| 字段名 | 类型 | 约束 / 索引 / 默认值 | 字段详细作用与业务说明 |
| :--- | :--- | :--- | :--- |
| `id` | `String(40)` | `PK`, 默认 `ver_<16位hex>` | 版本快照唯一标识。 |
| `project_id` | `String(40)` | `FK(projects.id)`, `INDEX`, `NOT NULL` | 所属项目 ID，项目删除时级联删除。 |
| `version_num` | `Integer` | `NOT NULL`, `UK(project_id, version_num)` | 项目内单调递增的版本序号（`1, 2, 3...`，界面展示为 `V1, V2, V3`）。 |
| `parent_version` | `Integer` | `NOT NULL`, `DEFAULT 0` | **版本血缘父节点 `Vk`**（首版或从零重构为 `0`，增量改图记录本轮实际基于的基线版本号），用于前端展示 `V2 (基于 V1)`。 |
| `nas_path` | `String(512)` | `NOT NULL` | 该版本已内联单文件 HTML 在 NAS 上的相对路径（如 `workspaces/zhangsan/prj_xxx/versions/v2/index.html`），预览与离线 ZIP 导出均直接读取此不可变文件。 |
| `referenced_hashes` | `Text` | `NOT NULL`, `DEFAULT '[]'` | JSON 数组，记录本版 HTML 源码中实际引用到的共享图元图片 SHA-256 列表；离线导出 ZIP 时按此列表从共享图元池精确打包 `assets/{hash}.png`，避免漏图或冗余打包。 |
| `run_id` | `String(40)` | `NULL` | 产出该版本的 `runs.id`（手工通过「导入 HTML」创建的版本为 `NULL`），用于将版本快照与对话记录/Trace 双向关联。 |
| `prompt_summary` | `String(240)` | `NOT NULL`, `DEFAULT ''` | 该版本生成需求的简短摘要（截断至前 240 字符，含所用 Profile 标记如 `[clinical-dark]`），用于画布底栏与版本抽屉快速辨识每一版改了什么。 |
| `created_at` | `DateTime(tz)` | `NOT NULL`, 默认 UTC | 版本原子落盘时间。 |

### 2.3 表 3：`runs`（Turn 对话执行轮次与审计记录表）

**表的定位与核心职责**：
- 记录用户的每一次「生成 / 迭代 / 剔除图元重跑」请求，与 `project_versions` **严格解耦**（一次成功的 `run` 产出一条 `project_versions`，一次失败/超时/中止的 `run` 保留完整报错与 Trace 供排查重试，但不占版本号）。
- 同时作为 **运维观测接口（`GET /api/ops/metrics`）** 的核心数据源，用于按用户统计调用次数、成功率与平均耗时。

**索引与约束**：
- 外键 `project_id -> projects.id ON DELETE CASCADE`（带索引）；`user_ldap` 与 `status` 均建索引以加速按人统计与启动僵尸任务扫描。

| 字段名 | 类型 | 约束 / 索引 / 默认值 | 字段详细作用与业务说明 |
| :--- | :--- | :--- | :--- |
| `id` | `String(40)` | `PK`, 默认 `run_<16位hex>` | 执行轮次唯一标识（Turn ID），也是 SSE 订阅接口 `/api/runs/{run_id}/stream` 与取消/重试接口的主键。 |
| `project_id` | `String(40)` | `FK(projects.id)`, `INDEX`, `NOT NULL` | 所属项目 ID。 |
| `user_ldap` | `String(64)` | `INDEX`, `NOT NULL` | 发起本轮任务的 LDAP 用户名，用于个人调用统计、权限校验与匹配其 `user_settings` BYOK 密钥。 |
| `prompt` | `Text` | `NOT NULL` | 用户输入的原始需求文本（API 校验 ≤ 5000 字符），用于对话流气泡展示与一键重试/剔除重跑时完整复现指令。 |
| `element_ids` | `Text` | `NOT NULL`, `DEFAULT '[]'` | JSON 数组，保存本轮实际挂载的图元 ID 列表（无论用户手选还是系统单段自动匹配命中，上限 12 个），供重试时沿用或排除。 |
| `element_snapshots_json` | `Text` | `NOT NULL`, `DEFAULT '[]'` | **冻结的图元展示快照 JSON**（含 `element_id`、`name`、`category`、`image_hash`、`image_url`、`auto_matched: bool`）。即使原图元日后被作者修改或软删除，历史对话留痕依然完整准确，且支持点击 `×` 剔除某个自动匹配图元并基于原基线重跑。 |
| `baseline_version` | `Integer` | `NOT NULL`, `DEFAULT 0` | 本轮启动前锚定的基线版本号 `Vk`（API 传参 `base_version`）。若本轮执行失败/超时/取消，系统依据此字段从 NAS 取回 `Vk` 覆盖还原本地工作区。 |
| `result_version` | `Integer` | `NULL` | 校验通过后产出的新版本号 `Vn`；任务运行中、失败、超时或中止时恒为 `NULL`。 |
| `status` | `String(24)` | `INDEX`, `NOT NULL`, `DEFAULT 'running'` | 任务生命周期状态机字段，枚举值：`running`（执行中）、`validating`（内联打包与校验中）、`success`（成功落盘）、`failed`（失败回滚）、`timeout`（硬超时强杀）、`cancelled`（用户主动中止）。 |
| `error_code` | `String(64)` | `NULL` | 结构化错误分类码（如 `AGENT_TIMEOUT`、`GATEWAY_ERROR`、`ARTIFACT_INVALID`、`SERVER_RESTARTED`、`CANCELLED`），便于前端分类提示与运维失败归因统计。 |
| `error_message_safe` | `Text` | `NULL` | 经 [sanitizer.py](file:///E:/GHK/Code/RequirementPlatform/backend/app/sanitizer.py) 脱敏后的**面向用户人话报错摘要**（已屏蔽 API Key、Cookie 与宿主机路径），直接展示在对话失败卡片中。 |
| `error_detail_safe` | `Text` | `NULL` | 经脱敏后的详细诊断堆栈/`stderr` 片段，供 `GET /api/runs/{run_id}/error-report` 导出脱敏诊断报告交给开发排查。 |
| `created_at` | `DateTime(tz)` | `NOT NULL`, 默认 UTC | 任务启动时间（前端实时计时器与耗时统计起点）。 |
| `finished_at` | `DateTime(tz)` | `NULL` | 任务进入终态的时间（`finished_at - created_at` 即为本轮总耗时）。 |

### 2.4 表 4：`run_events`（Trace 流式事件持久化与断线续传表）

**表的定位与核心职责**：
- 持久化存储每一轮 `run` 执行过程中产生的所有标准化 Trace 卡片事件（`thinking` / `read` / `edit` / `validate`）。
- 支撑 **SSE `afterSeq` 断线续传机制**：用户刷新网页或网络闪断重连时，后端先查 `SELECT * FROM run_events WHERE run_id = ? AND seq > afterSeq ORDER BY seq` 补推历史事件，再无缝衔接实时内存队列，确保 0 丢步、不乱序。

**索引与约束**：
- 联合唯一约束 `uq_run_event_seq (run_id, seq)`：严格保证单任务内序号唯一不重复。
- 复合查询索引 `ix_run_events_run_seq (run_id, seq)`：支撑高频 `afterSeq` 范围查询毫秒级返回。
- 外键 `run_id -> runs.id ON DELETE CASCADE`。

| 字段名 | 类型 | 约束 / 索引 / 默认值 | 字段详细作用与业务说明 |
| :--- | :--- | :--- | :--- |
| `id` | `Integer` | `PK`, `AUTOINCREMENT` | 自增物理主键（不暴露业务含义）。 |
| `run_id` | `String(40)` | `FK(runs.id)`, `UK/IX`, `NOT NULL` | 所属执行轮次 ID。 |
| `seq` | `Integer` | `UK/IX`, `NOT NULL` | 单个 `run` 内从 `1` 开始严格单调递增的事件序号，用作 SSE `id:` 与断线补推游标 `afterSeq`。 |
| `card_type` | `String(24)` | `NOT NULL` | 4 类标准 Trace 卡片分类：`thinking`（思考规划）、`read`（读取图元与代码）、`edit`（编写/修改文件）、`validate`（内联打包与校验落盘）。 |
| `payload_json` | `Text` | `NOT NULL` | 符合 `StandardTraceEvent` 契约且已脱敏的完整 JSON（含 `status`、`title`、`detail`、`duration_ms`、`timestamp`），前端 4 套外壳架构直接消费此字段渲染不同形态的 Trace 视图。 |
| `created_at` | `DateTime(tz)` | `NOT NULL`, 默认 UTC | 事件落库时间戳。 |

### 2.5 表 5：`elements`（LDAP 全员共享图元资源库表）

**表的定位与核心职责**：
- 平台唯一的**全员共享资产表**（所有 LDAP 登录用户可见、可检索、可挂载；仅创建人 `creator_ldap` 可编辑或软删除，预置种子图元全员只读）。
- 维持简洁的「**示意图图片（SHA-256 去重 Blob）+ 结构化文字规范（用途 + 交互行为 + 综合描述）**」形态，支撑单段自动关键词匹配与多模态看图还原。

| 字段名 | 类型 | 约束 / 索引 / 默认值 | 字段详细作用与业务说明 |
| :--- | :--- | :--- | :--- |
| `id` | `String(40)` | `PK`, 默认 `elm_<16位hex>` | 图元唯一标识（预置图元含 6 个固定只读种子）。 |
| `name` | `String(120)` | `NOT NULL` | 图元名称（接口校验 1–60 字符，如「脑部磁共振定位像」、「搜索筛选工具栏」），是自动匹配与前端检索的核心关键字。 |
| `category` | `String(48)` | `NOT NULL`, `DEFAULT '通用控件'` | 图元分类标签（如 `search` / `filter` / `table` / `detail` / `form` / `feedback` / `other` / `通用控件`），用于图元库分类筛选与自动匹配加权。 |
| `purpose` | `Text` | `NOT NULL`, `DEFAULT ''` | **用途与适用场景说明**（如“用于 16:9 影像控制台左侧序列监控区”），写入 `.context/elements/manifest.json` 帮助 AI 决定放在页面什么位置。 |
| `behavior` | `Text` | `NOT NULL`, `DEFAULT ''` | **交互行为与状态规范**（如“支持滚轮切层、拖拽调窗宽窗位、双击复位”），写入 `manifest.json` 指导 AI 写出真实可点击交互。 |
| `description` | `Text` | `NOT NULL` | 图元综合文字说明（兼容自由描述，与 `purpose`/`behavior` 共同作为 AI 的视觉+语义双轨输入）。 |
| `image_hash` | `String(64)` | `INDEX`, `NOT NULL` | 示意图文件的 SHA-256 哈希值。实现内容寻址去重存储，同时作为 HTML 引用路径 `./assets/{image_hash}.png` 的不可变键。 |
| `nas_image_path` | `String(512)` | `NOT NULL` | 图片在 NAS 共享池中的相对路径（如 `shared-elements/blobs/{image_hash}.png`）。 |
| `creator_ldap` | `String(64)` | `INDEX`, `NOT NULL` | 上传创建人的 LDAP 账号（系统预置种子为 `'system'`）；编辑与删除接口强制校验 `creator_ldap == current_user`。 |
| `version` | `Integer` | `NOT NULL`, `DEFAULT 1` | 图元元数据乐观锁版本号，每次编辑自增 1。 |
| `is_deleted` | `Boolean` | `INDEX`, `NOT NULL`, `DEFAULT False` | **软删除标记**。删除图元时仅置 `True` 隐藏，不删底层 NAS Blob，确保所有历史项目版本（`project_versions`）与历史对话留痕永不裂图。 |
| `is_preset` | `Boolean` | `NOT NULL`, `DEFAULT False` | 预置种子图元标记（`True` 时全员只读，禁止前端修改或删除）。 |
| `created_at` | `DateTime(tz)` | `NOT NULL`, 默认 UTC | 图元入库时间。 |
| `updated_at` | `DateTime(tz)` | `NOT NULL`, 自动更新 UTC | 图元最近编辑时间。 |

### 2.6 表 6：`user_settings`（个人 BYOK 加密密钥表）

**表的定位与核心职责**：
- 落地架构决策「**个人独立 Key**」：每位员工按 LDAP 账号独立维护自己的 API Key，实现额度核算隔离、坏 Key 故障隔离与跨终端自动复用。
- **零明文安全红线**：数据库只存 Fernet 对称加密密文与脱敏掩码；任何接口、日志、SSE 事件、报错报告均绝不回显明文 Key，仅在拉起子进程瞬间于内存中解密并注入私有 `env`。

| 字段名 | 类型 | 约束 / 索引 / 默认值 | 字段详细作用与业务说明 |
| :--- | :--- | :--- | :--- |
| `user_ldap` | `String(128)` | `PK` | 所属员工 LDAP 域账号，严格按当前登录 Cookie 身份读写，杜绝跨用户访问。 |
| `api_key_encrypted` | `Text` | `NOT NULL` | 使用服务端环境变量 `KEY_ENCRYPTION_SECRET` 经 `cryptography.fernet.Fernet` 加密后的密文串。**注意：生产环境必须固定 `KEY_ENCRYPTION_SECRET`，否则容器重建后无法解密历史记录。** |
| `api_key_masked` | `String(32)` | `NOT NULL` | 脱敏展示掩码（如 `sk-****1234`），供顶部栏 BYOK 状态胶囊与配置弹窗安全展示，让用户确认当前配的是哪把 Key。 |
| `updated_at` | `DateTime(tz)` | `NOT NULL`, 自动更新 UTC | 最近一次保存或更新个人 Key 的时间。 |

---

## 3. 文件系统、NAS 隔离与图元统一引用设计（Gate 2 · `PF-001, PF-005`）

### 3.1 本地跑盘 + NAS 原子持久化目录布局

```text
# 1. 宿主机本地 SSD 工作区（锁定 Agent cwd，保障 --resume 100% 命中；Windows 开发映射到 ./backend/local_ssd_data/）
/data/work/{user_ldap}/{project_uuid}/
├── index.html / styles.css / data.js / app.js  # 多文件拆写防截断，执行前从 NAS 同步基线 Vk 覆盖；退出后自动内联打包
└── .context/elements/                          # 本轮任务启动前生成的只读图元快照
    ├── manifest.json                           # 图元名称、用途、交互说明与 ./assets/ 引用映射清单
    └── {sha256}.{ext}                          # 本轮手选或自动匹配图元的图片拷贝

# 2. 宿主机本地 SSD 个人隔离 HOME（凭证 / 会话 / 缓存物理隔离，多人并行互不干扰）
/data/cc_home/{user_ldap}/.claude/              # Claude Code 独立会话（--resume）与运行时状态目录

# 3. 共享 NAS 持久化目录（与容器/个人会话目录解耦；Windows 开发映射到 ./backend/nas_storage/）
/mnt/nas/req-platform/
├── shared-elements/blobs/
│   └── {sha256}.{ext}                          # 按 Hash 不可变存储的共享图元图片池（先写 .tmp 再 rename）
└── workspaces/{user_ldap}/{project_uuid}/
    └── versions/
        ├── v1/index.html                       # 已内联单文件，校验通过后先写 .tmp + fsync 再 rename 原子落盘
        └── v2/index.html
```

### 3.2 图元逻辑引用统一约定：`./assets/{sha256}.{ext}`

- **物理存储独立**：图元图片物理文件独立存于 NAS 共享池 `/mnt/nas/req-platform/shared-elements/blobs/{sha256}.{ext}`，与任何用户/项目目录解耦。
- **HTML 源码统一写相对引用**：System Prompt 与 `manifest.json` 约定 Agent 在 HTML 中引用图元图片时**统一写 `./assets/{sha256}.{ext}`**，带来两大工程收益：
  1. **离线 ZIP 导出零重写**：打包 ZIP 时无需正则改写 HTML 路径，直接把 `referenced_hashes` 对应的文件塞进 ZIP 内 `assets/{sha256}.{ext}` 目录即可；
  2. **在线预览按 Hash 内联**：预览接口读取 NAS 源 HTML 后，匹配 `./assets/([a-f0-9]{64})\.(png|jpg|webp)`，从共享图元目录读取 Blob 临时替换为 `data:image/{ext};base64,{data}`（不修改 NAS 源文件）。

```json
{
  "run_id": "uuid",
  "elements": [
    {
      "element_id": "preset-table",
      "name": "数据表格",
      "category": "table",
      "purpose": "展示结构化列表并支持行操作",
      "behavior": "点击行查看详情，支持空状态展示",
      "image_hash": "e3b0c442...",
      "local_image_path": ".context/elements/e3b0c442.png",
      "html_src": "./assets/e3b0c442.png"
    }
  ]
}
```

### 3.3 端到端数据流图（BYOK 密钥 · 图元复用 · 产物落盘与导出）

```mermaid
flowchart LR
    subgraph BYOK["1. 个人 BYOK 密钥流（零明文落盘与回显）"]
        K1["用户输入个人 API Key"] -->|"PUT /api/user/api-key"| K2["crypto.py Fernet 加密"]
        K2 -->|"密文 + sk-****掩码"| K3["user_settings 表"]
        K3 -->|"执行前内存解密"| K4["子进程 env: ANTHROPIC_AUTH_TOKEN\n+ 独立 HOME=/data/cc_home/{uid}"]
        K4 -->|"stdout / stderr"| K5["sanitizer.py 密钥与路径脱敏\n写入 run_events"]
    end

    subgraph ELEM["2. 共享图元与 ./assets/{sha256} 复用流"]
        E1["上传图元 PNG"] -->|"SHA-256 去重"| E2["NAS shared-elements/blobs/{hash}.png\n+ elements 元数据表"]
        E2 -->|"手选或自动匹配（≤12 个）"| E3["SSD .context/elements/\n图片快照 + manifest.json"]
        E3 -->|"HTML 统一写相对引用"| E4["./assets/{sha256}.png"]
    end

    subgraph BUILD["3. 本地 SSD 跑盘与 NAS 原子持久化流"]
        B1["NAS 基线版本 Vk\nversions/v{k}/index.html"] -->|"执行前同步覆盖"| B2["SSD /data/work/{uid}/{pid}/"]
        E3 --> B2
        B2 -->|"claude -p --model LOCKED_MODEL_ID\n+ --plugin-dir"| B3["Agent 生成多文件\nHTML / CSS / JS"]
        B3 -->|"validator.py"| B4["自动内联为单文件 HTML\n+ html5lib & 无外链校验（≤10MB）"]
        B4 -->|"校验通过: .tmp + fsync + rename"| B5["NAS versions/v{n}/index.html\n+ project_versions / current_version=N"]
    end

    subgraph OUT["4. 预览与离线交付分流（共用同一份 NAS 源 HTML）"]
        B5 --> O1["在线预览 GET .../preview\n临时替换 ./assets/{hash} 为 Base64"]
        E2 -->|"按 hash 读 Blob"| O1
        O1 --> O2["前端 iframe.srcdoc\nsandbox=allow-scripts allow-forms"]

        B5 --> O3["离线导出 GET .../export\n注入断网 CSP + 打包 assets/{hash}.png"]
        E2 -->|"按 referenced_hashes 打包"| O3
        O3 --> O4["{project}_V{n}_offline.zip\n双击本地离线打开"]
    end
```

---

## 4. 引擎封装、鉴权、ASR 与导出机制

### 4.1 任务状态机与 `BaseAgentRunner`（Gate 3 · `PF-002, PF-003`）

```mermaid
stateDiagram-v2
    [*] --> running: 提交任务（占项目锁 + 并发槽 ≤10，满额直接 429；有手选则用手选，否则自动匹配图元快照）
    running --> validating: Agent 正常退出（自动内联打包多文件为单文件 HTML）
    running --> failed: 进程崩溃 / 网关报错 / 服务重启清理
    running --> timeout: 达到可配硬超时（proc.kill()）
    running --> cancelled: 用户主动中止任务
    validating --> success: HTML 合法且无外部 HTTP/HTTPS 依赖
    validating --> failed: 产物缺失、语法错误或检出外链标签
    success --> [*]: .tmp+fsync+rename 写 NAS vN，更新 current_version=N，释放互斥锁
    failed --> [*]: result_version=NULL，用 Vk 还原本地 workdir，释放互斥锁
    timeout --> [*]: result_version=NULL，用 Vk 还原本地 workdir，释放互斥锁
    cancelled --> [*]: result_version=NULL，用 Vk 还原本地 workdir，释放互斥锁
```

#### 核心生成、SSE 断线续接与剔除重跑时序图

```mermaid
sequenceDiagram
    autonumber
    actor UI as 浏览器前端
    participant API as FastAPI / RunManager
    participant DB as DB (SQLite/PG)
    participant FS as SSD + NAS + Plugins
    participant CC as Claude CLI + New API

    UI->>API: POST /api/projects/{id}/runs (prompt, base_version=Vk, profile_id)
    API->>DB: 校验个人 BYOK + CAS 占项目锁 + 检查全局并发 ≤10
    alt 未配置 BYOK / 锁冲突 / 并发满额
        API-->>UI: 400 API_KEY_REQUIRED / 409 PROJECT_BUSY / 429 TOO_MANY_REQUESTS
    else 抢占成功
        API->>DB: 若未手选且 auto_match=true，按关键词匹配 elements（≤12）
        API->>FS: 同步 NAS 基线 Vk 与 .context/elements/manifest.json 至 SSD
        API->>DB: 写入 runs(status=running, element_snapshots_json)
        API-->>UI: 202 RunOut (run_id, used_elements)
    end

    UI->>API: GET /api/runs/{run_id}/stream?afterSeq=k
    API->>DB: 补查 seq > k 的历史 run_events 并建立实时 SSE 流
    API->>CC: 启动无头子进程 (--model Sonnet + --plugin-dir + 解密 BYOK + 个人 cc_home)
    loop 流式输出与脱敏落库
        CC-->>API: stream-json NDJSON 事件
        API->>DB: sanitizer 脱敏后持久化 run_events
        API-->>UI: 实时推送 Trace 卡片 (thinking / read / edit / validate)
    end

    CC-->>API: 子进程退出（进入 validating）
    API->>FS: 多文件自动内联 + html5lib 与无外链校验（≤10MB）
    alt 校验通过
        API->>FS: .tmp + fsync + rename 原子写入 NAS versions/vN/index.html
        API->>DB: 写入 project_versions(vN)，置 runs.status=success，释放锁
        API-->>UI: SSE finish (result_version=N)
        UI->>API: GET /api/projects/{id}/versions/N/preview
        API-->>UI: 返回 Base64 内联 HTML 至沙箱 iframe
    else 校验失败 / 超时 / 用户取消
        API->>FS: 用基线 Vk 还原 SSD 工作区
        API->>DB: runs.result_version=NULL，写入 error_code，释放锁
        API-->>UI: SSE error（展示人话失败卡片与诊断导出入口）
    end

    opt 用户勾选剔除不满意图元并重跑
        UI->>API: POST /api/runs/{run_id}/retry (exclude_element_ids)
        API-->>UI: 沿用原基线 Vk 排除指定图元直接开启新 Turn (202 RunOut)
    end
```

- **Claude Code CLI 容器实测固化参数（[cc_cli.py](file:///E:/GHK/Code/RequirementPlatform/backend/app/runners/cc_cli.py) · 容器内 `@anthropic-ai/claude-code` `2.1.334` 已验通）**：
  ```bash
  HOME=/data/cc_home/{user_ldap} \
  ANTHROPIC_BASE_URL=<normalized_gateway_url> \
  ANTHROPIC_AUTH_TOKEN=<decrypted_user_byok_key> \
  CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 \
  claude -p \
    --model <LOCKED_MODEL_ID> \
    --plugin-dir /app/plugins/<profile_id> \
    --output-format stream-json \
    --verbose \
    --tools Read,Write,Edit,Glob,Grep \
    --allowedTools Read,Write,Edit,Glob,Grep \
    --permission-mode acceptEdits \
    --permission-prompts none \
    [--resume <session_uuid>]
  ```
- **工具白名单（容器实测已固化 · 待内网最终签收）**：已通过 `--tools` 与 `--allowedTools` 双参数锁定正选白名单 `Read,Write,Edit,Glob,Grep`（彻底禁用 `Bash/Shell`、`WebFetch`、`WebSearch` 等越界或联网工具），`cwd` 锁定 `/data/work/{uid}/{pid}/`。
- **BYOK 注入、个人 `cc_home` 隔离、协议路由与防死循环加固**：
  - 每次执行前，后端根据 `user_ldap` 从 `user_settings` 读取并使用 `KEY_ENCRYPTION_SECRET` 解密其个人 BYOK Key，为该用户自动准备独立目录 `HOME=/data/cc_home/{user_ldap}/.claude`，注入 `ANTHROPIC_BASE_URL` 与 `ANTHROPIC_AUTH_TOKEN`，日志/Trace 经 [sanitizer.py](file:///E:/GHK/Code/RequirementPlatform/backend/app/sanitizer.py) 全量脱敏；
  - **协议路由机制**：请求格式由 `/v1/messages` 协议路径决定，模型名仅作网关渠道路由（`cc_cli.py` 自动剥离网关 URL 末尾 `/v1`，无需自写响应格式转换分支）；运行时通过 `--model $LOCKED_MODEL_ID` 强锁 **Claude Sonnet**（原生支持 Vision）；
  - **缓冲与收敛保护**：采用 `8MB` NDJSON 流式读缓冲防止大文件工具输出截断，并内置 **14 次工具调用早停收敛保护**（`index.html` 已落盘且有效时提前收敛进入 `validating`，防陷入反复 `Edit` 死循环）。
- **风格插件包挂载（`--plugin-dir`）**：根据请求 `profile_id`（`clinical-dark` / `industrial-light` / `standard-balanced`）读取只读 `/app/plugins/<profile_id>` 并挂载 `--plugin-dir` 与对应 `SKILL.md` 规范。
- **单段图元自动直用与多文件内联打包**：
  - 提交生成时若用户未在折叠区手动点选且 `auto_match_elements=True`，后端直接按关键词/分类匹配 `elements` 表相关图元，与手选分支统一生成 `.context/elements/manifest.json` + 图片快照后直入 `running`（无中间弹窗等待）；
  - 结果快照记入 `runs.element_snapshots_json`（标明 `auto_matched: true/false`），前端在消息气泡下展示留痕并支持勾选剔除后调用 `POST /api/runs/{run_id}/retry`（`{ exclude_element_ids }`）在原基线上重跑；
  - 新建原型按 `styles.css`、`data.js`、`app.js`、`index.html` 4 文件拆写防单次输出截断，退出后由 [validator.py](file:///E:/GHK/Code/RequirementPlatform/backend/app/validator.py) 自动合并内联为单文件并做 `html5lib` 与外链校验（`≤ 10 MB`）。
- **HTML 校验器**：确认 `index.html` 存在、非空、`≤ 10 MB`，经 `html5lib`/`lxml` 语法解析通过，且正则扫描 `<script src>` / `<link href>` / `<img src>` / CSS `url(...)` 不包含 `http://`、`https://`、`//` 外部依赖。

### 4.2 在线预览内联与离线统一 ZIP 导出（`PF-005`）
- **在线预览（`GET .../versions/{ver}/preview`）**：读取 NAS `versions/v{ver}/index.html`，将 `./assets/{hash}.png`（及兼容常见图元扩展名）替换为 Base64 Data URI 返回前端 `iframe.srcdoc`（`sandbox="allow-scripts allow-forms"`，宽高 `100%` 自适应窗口，防 401 裂图）。
- **离线统一 ZIP 导出（`GET .../versions/{ver}/export`）**：无论是否引用图元，统一输出 `{project_name}_V{ver}_offline.zip`：
  - `index.html`：直接注入断网 CSP（`default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'none'; base-uri 'none'; form-action 'none'`），保持自适应浏览器窗口，**不套 `srcdoc` 壳**以防本地 `file://` 打开时相对路径 `./assets/` 被同源策略拦截；
  - `assets/{sha256}.{ext}`：打包 `referenced_hashes` 命中的全部图元图片。

### 4.3 LDAP 鉴权与内网 16kHz WAV 语音转写（Gate 5 · `PF-001` / `F4.4`）
- **AD LDAP Search + Bind**：
  1. 先用只读服务账号 `AUTH_LDAP_BIND_DN` + `AUTH_LDAP_BIND_PASSWORD` Bind 到 `AUTH_LDAP_SERVER_URI`；
  2. 在 `AUTH_LDAP_USER_SEARCH_BASE` 下按 `AUTH_LDAP_USER_SEARCH_FILTER`（如 `(sAMAccountName={username})`）检索用户 DN 及姓名/邮箱属性；
  3. 再用查得的用户 DN + 用户输入密码执行第二次 Bind 校验，通过后签发 HS256 JWT 存入 `HttpOnly; SameSite=Lax` Cookie（开发期 `.env` 设 `AUTH_LDAP_ENABLED=false` 时允许本地 Mock 登录）。
- **语音转文字（`POST /api/asr/transcribe`）**：
  - **零 `ffmpeg` 方案**：前端通过 Web Audio API (`AudioContext` + `ScriptProcessor`/`AudioWorklet`) 在浏览器端直接重采样并封装为 **16kHz 单声道 PCM16 WAV**（限制 `≤ 60s`、`≤ 10 MB`）；
  - 后端检验 LDAP 会话后，在内存中通过 `httpx` 直接 `multipart/form-data` 调用 `{ASR_BASE_URL}/v1/audio/transcriptions`（默认 `model=paraformer-large-asr-zh`，备选 `qwen3-asr-0.6b`，无需 API Key），返回 `{ "text": "..." }`，音频全程不落盘；
  - 前端将识别文字**追加**填入输入框光标/末尾，由用户人工微调后再发送。

### 4.4 `.env.example` 配置模板（与根目录 `.env.example` 同步，脱敏占位符）

```ini
# 应用、PostgreSQL 与加密主密钥
APP_PORT=8000
COOKIE_SECURE=false
DATABASE_URL=postgresql+asyncpg://protoforge:replace-with-strong-db-password@postgres:5432/protoforge
STORAGE_WORK_DIR=/data/work
STORAGE_NAS_DIR=/mnt/nas/req-platform
CC_HOME_ROOT=/data/cc_home
PLUGINS_DIR=/app/plugins
JWT_SECRET=replace-with-32byte-random-secret
KEY_ENCRYPTION_SECRET=replace-with-url-safe-base64-32byte-fernet-key

# 公司 AD LDAP（AUTH_LDAP_ENABLED=false 时启用本地开发 Mock 登录）
AUTH_LDAP_ENABLED=false
LDAP_MODE=mock
AUTH_LDAP_SERVER_URI=ldap://<ldap-host>:389
AUTH_LDAP_BIND_DN=<service-account>@<domain>
AUTH_LDAP_BIND_PASSWORD=<service-account-password>
AUTH_LDAP_USER_SEARCH_BASE=OU=YourOrg,DC=example,DC=com
AUTH_LDAP_USER_SEARCH_FILTER=(sAMAccountName={username})

# 主力引擎 + 锁定模型 + BYOK（运行时注入用户解密 BYOK 密钥）
LLM_DEFAULT_ENGINE=cc_cli
LLM_GATEWAY_BASE_URL=http://<new-api-host>/v1
LOCKED_MODEL_ID=claude-sonnet-4-6
REQUIRE_BYOK=true
MAX_CONCURRENT_RUNS=10
RUN_TIMEOUT_SECONDS=600
# 容器实测固化 5 项工具白名单（禁 Bash / 联网工具，AC-17 核对依据）
AGENT_ALLOWED_TOOLS=Read,Write,Edit,Glob,Grep

# 内网 ASR 服务（OpenAI 兼容一次性转写接口）
ASR_BASE_URL=http://<asr-host>:9998
ASR_MODEL=paraformer-large-asr-zh
```

### 4.5 M3 双维风格实验体系（前端外壳 vs 后端生成规范）

1. **维度一 · 前端工作台外壳架构（[themes.ts](file:///E:/GHK/Code/RequirementPlatform/frontend/src/themes.ts) + `index.css`）**：100% 语义 CSS Token（`--pf-*`）驱动，零后端改动、单帧无闪烁实时切换：
   - **4 套结构布局方案（`ShellLayout`）**：`floating-figma`（Figma UI3 浮岛画布 + 折叠摘要药丸）、`split-v0`（Vercel v0 / Linear 44px 超薄单顶栏左话右画）、`clinical-console`（Siemens iX 暗室控制台 + 底部版本轨 + 仪器日志流）、`editorial-tabs`（IBM Carbon 暖灰纸感 + 顶部横向版本标签页）。
   - **5 套配色主题（`ShellTheme`）**：`geist-light`、`figma-light`、`carbon-warm`、`clinical-dark`、`linear-dark`。
2. **维度二 · AI 生成产物规范配置包（[profiles.py](file:///E:/GHK/Code/RequirementPlatform/backend/app/profiles.py) + `plugins/`）**：通过 `--plugin-dir` 挂载只读 CC Plugin（`clinical-dark` / `industrial-light` / `standard-balanced`）控制生成产物视觉与交互规范，支持多版本同屏盲评定档。

---

## 5. REST API、SSE 与 Trace 事件契约

### 5.1 FastAPI 接口总表

| 模块 | Method & Path | 请求参数 / Body | 响应格式 |
| :--- | :--- | :--- | :--- |
| **Auth** | `POST /api/auth/login` | `{ username, password }` | `200 { ldap_username, display_name, auth_mode }` + Set-Cookie |
| | `POST /api/auth/logout` | — | `200 { ok: true }` |
| | `GET /api/auth/me` | — | `200 { ldap_username, display_name, auth_mode }` / `401` |
| **BYOK/Runtime** | `GET /api/user/api-key` | — | `200 { configured, masked_key, locked_model, engine_type }`（永不返回明文） |
| | `PUT /api/user/api-key` | `{ api_key }` | `200 { configured: true, masked_key, locked_model, engine_type }` |
| | `DELETE /api/user/api-key` | — | `200 { ok: true }` |
| | `GET /api/config/runtime` | — | `200 { engine_type, locked_model, task_timeout_sec, max_concurrent_runs, asr_configured, require_byok }` |
| | `GET /api/profiles` | — | `200 ProfileOut[]`（读取 `plugins/` 风格预设包列表） |
| | `GET /api/ops/metrics` | — | `200 OpsMetricsOut`（实时并发槽位、按人成功/失败统计与耗时） |
| **Projects** | `GET /api/projects` | — | `200 ProjectOut[]` |
| | `POST /api/projects` | `{ name }`（1–80 字符） | `201 ProjectOut` |
| | `PATCH /api/projects/{id}` | `{ name }`（1–80 字符） | `200 ProjectOut` |
| | `DELETE /api/projects/{id}` | — | `200 { ok: true }` / `409 PROJECT_BUSY` |
| | `GET /api/projects/{id}` | — | `200 ProjectOut`（配套 `/runs` 与 `/versions` 获取历史与版本） |
| | `GET /api/projects/{id}/versions/{ver}/preview` | — | `200 text/html`（图元 Base64 临时内联） |
| | `GET /api/projects/{id}/versions/{ver}/export` | — | `200 application/zip`（`index.html` + `assets/`） |
| **Elements** | `GET /api/elements` | `?q=&category=` | `200 ElementOut[]` |
| | `POST /api/elements/upload` | `multipart/form-data`（`image ≤ 5MB`） | `200 { image_hash, image_url, width, height, size_bytes }` |
| | `POST /api/elements` | `{ name, category, purpose, behavior, description, image_hash }` | `201 ElementOut` |
| | `PUT /api/elements/{id}` | JSON（仅创建人） | `200 ElementOut` / `403 FORBIDDEN` |
| | `DELETE /api/elements/{id}` | —（仅创建人软删除） | `200 { ok: true }` / `403 FORBIDDEN` |
| | `GET /api/elements/assets/{image_hash}.png` | — | `200 image/png`（LDAP 鉴权 + 强缓存，供图元区与留痕展示） |
| **Runs/SSE** | `POST /api/projects/{id}/runs` | `{ prompt, element_ids, base_version, auto_match_elements, profile_id }` | `202 RunOut` / `400 API_KEY_REQUIRED` / `409 PROJECT_BUSY` / `429 TOO_MANY_REQUESTS` |
| | `POST /api/runs/{run_id}/cancel` | —（中止运行中的轮次并回滚） | `200 { ok: true }` |
| | `GET /api/runs/{run_id}/stream` | `?afterSeq=0` | `200 text/event-stream`（补推 + 实时流） |
| | `POST /api/runs/{run_id}/retry` | `{ exclude_element_ids?: string[] }`（可选剔除不满意图元重跑） | `202 RunOut` / `400 API_KEY_REQUIRED` / `409 PROJECT_BUSY` / `429 TOO_MANY_REQUESTS` |
| | `GET /api/runs/{run_id}/error-report` | — | `200 application/json`（脱敏诊断报告） |
| **ASR** | `POST /api/asr/transcribe` | `multipart/form-data`（16kHz WAV `audio ≤ 60s / 10MB`） | `200 { text }` / `400 AUDIO_TOO_LARGE` / `503 ASR_UNAVAILABLE` |

> **兼容扩展接口**：后端另保留 `POST /api/projects/{id}/import-html`（导入既有离线 HTML 为 `V1`）与 `POST /api/projects/{id}/baseline`（回滚或指定当前迭代基线）。原 `model_configs` 表与 `/api/config/model` 已在 `v1.0` 彻底裁剪，平台仅保留 `.env` 单一真相源锁定 `cc_cli` + Claude Sonnet。

### 5.2 标准 Trace 事件结构（`StandardTraceEvent`）

```json
{
  "run_id": "run_uuid",
  "seq": 12,
  "card_type": "thinking | read | edit | validate",
  "status": "running | success | error",
  "title": "面向用户的人话摘要",
  "detail": "已脱敏详情（屏蔽 BYOK 密钥/Cookie，宿主机与 NAS 绝对路径替换为 <workspace>/）",
  "duration_ms": 120,
  "timestamp": "2026-12-02T12:00:00Z"
}
```

---

## 6. 验证状态矩阵（已实测固化 vs 待内网收口）

### 6.1 已完成实测固化（Passed · 截至 2026-12-04）

| 验证项 | 验证环境与实测结论 |
| :--- | :--- |
| **前端构建与后端单测全绿** | Debian 12 实测：`frontend` `npm run build`（`tsc -b && vite build`）0 报错；`backend` `pytest -v` **10/10 全绿通过**（含并发 CAS 锁优先抢占、BYOK 隔离与统一离线 ZIP 断言）。 |
| **企业 AD LDAP 两步 `Search + Bind`** | Debian 12 裸机验收环境实测登录成功：服务账号 Bind + `SUBTREE` Search 真实 DN + 用户密码二次 Bind（真实域/服务账号仅存于 `.env.dev`）。 |
| **内网网关端到端生成 + 血缘 + ZIP 导出** | Debian 12 + 内网网关（Anthropic `/v1/messages` + `claude 2.1.335`）实测全通：自动匹配图元 + `Read` 读图 + `industrial-light` 产出 `V1` → `--resume` 迭代 `V2 ← V1` → Focus 分叉 `V3 ← V1`（切换 `clinical-dark`）+ 离线 ZIP 导出可用。 |
| **多人并发隔离与图元自愈** | 4 名真实 AD 同事并发实战，独立 `work/`、`cc_home/` 与 CIFS NAS `workspaces/` 物理隔离零串号；6 个预置图元 NAS 缺失自愈补写通过（`200 OK`）。 |
| **Claude Code CLI 工具白名单与插件加载** | 容器及裸机均跑通 `--tools/--allowedTools Read,Write,Edit,Glob,Grep`（零 Bash/联网）与只读 `--plugin-dir`（3 套 Profile 就绪）。 |
| **前端 4 架构 + 5 色板浏览器实测** | `1440x900` 全量验收 0 控制台报错、0 网络错误、深浅切换零闪烁。 |

### 6.2 待收口项（Pending）

1. **前端边界手工抽验**：补充点验 `AC-15`（生成中 F5 刷新 SSE 断线补推）、`AC-23`（点击气泡图元 `×` 一键剔除重跑）、`AC-17`（对抗越权 Prompt 拦截）及 `AC-10` 仅点 Focus 后 F5 刷新回归。
2. **内网 ASR 联调**：接入 `{ASR_BASE_URL}` 后实测 `/ready` 与 `/v1/audio/transcriptions`（`paraformer-large-asr-zh`）16kHz WAV 语音转写。
3. **生产机 Docker Compose 上线与 10 并发压测**：使用 `.env.prod` + [docker-compose.prod.yml](file:///E:/GHK/Code/RequirementPlatform/deploy/docker-compose.prod.yml) 拉起全栈，运行 [stress_test_concurrent.py](file:///E:/GHK/Code/RequirementPlatform/ops/stress_test_concurrent.py) 记录 CPU/内存峰值与零僵尸进程，挂载 `/mnt/nas/req-platform` 并将 [backup_pg.sh](file:///E:/GHK/Code/RequirementPlatform/ops/backup_pg.sh)、[cleanup_stale_workdirs.sh](file:///E:/GHK/Code/RequirementPlatform/ops/cleanup_stale_workdirs.sh) 接入 `crontab`。
