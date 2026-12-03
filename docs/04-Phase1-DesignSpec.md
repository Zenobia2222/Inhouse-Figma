# AI 交互原型工作台（智能交互需求管理平台）Design Specification（v0.9.1 冻结版）

> **版本与状态**：v0.9.1 冻结版（2026-12-02 · 含 Mentor Pivot + 简化决策：BYOK 锁模型 + 单段图元自动直用，取消两段式 `AskUserQuestion` / `awaiting_confirm`，全套 6 份文档统一轨道，待 M0 实测回填后升 v1.0）  
> **上游需求与规格**：[01-Phase1-云文档审阅版.md](file:///E:/GHK/Code/RequirementPlatform/docs/01-Phase1-云文档审阅版.md)（v0.9.1） / [02-Phase1-详细UserStory.md](file:///E:/GHK/Code/RequirementPlatform/docs/02-Phase1-详细UserStory.md)（v0.9.1） / [03-Phase1-SFS软件功能规格说明书.md](file:///E:/GHK/Code/RequirementPlatform/docs/03-Phase1-SFS软件功能规格说明书.md)（v0.9.1，承接 `PF-001 ~ PF-005`）  
> **下游验收与排期**：[05-Phase1-验收标准与测试清单.md](file:///E:/GHK/Code/RequirementPlatform/docs/05-Phase1-验收标准与测试清单.md)（v0.9.1，`AC-01 ~ AC-23`） / [06-Phase1-Milestones与开发排期.md](file:///E:/GHK/Code/RequirementPlatform/docs/06-Phase1-Milestones与开发排期.md)（v0.9.1） / [ProtoForge-Milestone规划.md](file:///E:/GHK/Code/RequirementPlatform/docs/ProtoForge-Milestone规划.md)（v0.1 ~ v1.0）  
> **职责定位**：定义技术栈、单仓拓扑、SQLAlchemy 数据库（7 张核心表）、NAS/SSD/个人 `cc_home` 隔离存储、Claude Code 无头封装（BYOK 锁 Sonnet + 只读 `--plugin-dir` 风格包）、16kHz WAV 语音转写与 REST/SSE 契约。

---

> **设计图表导航（评审速查）**
>
> | 视图类型 | 对应章节 / 位置 | 核心说明 |
> | :--- | :--- | :--- |
> | **实际文件结构** | [1.2 节](file:///E:/GHK/Code/RequirementPlatform/docs/04-Phase1-DesignSpec.md#L35) & [3.1 节](file:///E:/GHK/Code/RequirementPlatform/docs/04-Phase1-DesignSpec.md#L320) | Monorepo 源码结构 + SSD 运行时工作区 / NAS 持久化目录布局 |
> | **系统架构图** | [1.3 节](file:///E:/GHK/Code/RequirementPlatform/docs/04-Phase1-DesignSpec.md#L81) | 浏览器客户端 / FastAPI 单容器 / SSD + NAS + AD + New API + ASR 三层架构 |
> | **数据库 ER 图** | [2.0 节](file:///E:/GHK/Code/RequirementPlatform/docs/04-Phase1-DesignSpec.md#L149) | `projects` / `project_versions` / `runs` / `run_events` / `elements` / `user_settings` / `model_configs` |
> | **端到端数据流图** | [3.3 节](file:///E:/GHK/Code/RequirementPlatform/docs/04-Phase1-DesignSpec.md#L365) | BYOK 加密密钥流、图元 `./assets/{sha256}` 复用流、SSD→NAS 原子落盘与预览/ZIP 分流 |
> | **流程图与时序图** | [4.1 节](file:///E:/GHK/Code/RequirementPlatform/docs/04-Phase1-DesignSpec.md#L405)（[时序图](file:///E:/GHK/Code/RequirementPlatform/docs/04-Phase1-DesignSpec.md#L422)） | 任务状态机 + 提交/并发控制/SSE 补推/剔除重跑核心时序图 |
> | **业务主流程图** | [01-Phase1-云文档审阅版.md（Figure 1）](file:///E:/GHK/Code/RequirementPlatform/docs/01-Phase1-云文档审阅版.md#L29-L41) | 登录 → 图元库 → 对话生成 → 沙箱预览 → ZIP 导出端到端业务闭环 |

## 1. 技术栈定型、单仓拓扑与部署架构

### 1.1 技术栈与运行环境定型

| 层级 | 本地开发（Windows / Docker 联调） | 生产部署（Linux + Docker Compose） | 工程规范 |
| :--- | :--- | :--- | :--- |
| **仓库形态** | 单仓 Monorepo（`backend/` + `frontend/` + `plugins/` + `deploy/` + `ops/`） | 同左，Docker Compose 一键编排 | 同仓联调，统一根目录 `.env.example` |
| **前端** | **React 18** + TypeScript + Vite | 静态构建产物（`frontend/dist/`）由后端/Nginx 托管 | 复用 `v0.0.5.html` 沙箱内核，画布全量自适应窗口 |
| **后端** | **FastAPI**（Python 3.12，`asyncio` 进程内调度） | 同左（容器内预装 Node 24 + `@anthropic-ai/claude-code` + `@deepseek-ai/dsh`） | 路径统一使用 `pathlib.Path`，跨平台兼容 Win/Linux |
| **数据库** | 宿主机本地 SSD **SQLite（WAL 模式）** | 同机 Docker Compose **PostgreSQL 16** | **SQLAlchemy 2.0** 统一通过 `DATABASE_URL` 适配；**严禁将 SQLite 放 NAS** |
| **持久化存储** | `./backend/local_ssd_data/` + `./backend/nas_storage/` | SSD `/data/work` + 个人 `/data/cc_home/{uid}` + **NAS**（`/mnt/nas/req-platform/`） | 本地 SSD 跑盘 → 校验与单文件内联打包后 `.tmp`+`rename` 原子同步 NAS |
| **AI 引擎层** | `dsh_cli` / `dsh_gateway` / Mock 联调 | 容器内 `claude` CLI + **New API**（`cc_cli` 为主力） | `BaseAgentRunner` 抽象（锁定 `LOCKED_MODEL_ID` / Claude Sonnet，注入用户 BYOK Key + 只读 `--plugin-dir`，预留 DSH） |
| **认证与语音** | AD 两步代码 / `AUTH_LDAP_ENABLED=false` Mock + `localhost` HTTPS | AD LDAP Search+Bind + **Nginx HTTPS** + 内网 **ASR** | JWT 存 `HttpOnly` Cookie；前端 Web Audio 直出 **16kHz PCM16 WAV** |

### 1.2 单仓 Monorepo 目录结构

```text
RequirementPlatform/
├── backend/
│   ├── app/
│   │   ├── main.py              # FastAPI 入口 + lifespan 僵尸任务清理 + 全量 REST/SSE 路由
│   │   ├── config.py            # Pydantic Settings（读取 .env、KEY_ENCRYPTION_SECRET、LOCKED_MODEL_ID）
│   │   ├── crypto.py            # Fernet 对称加密 & API Key 脱敏掩码（user_settings）
│   │   ├── database.py          # Async SQLAlchemy 2.0 Engine / Session（SQLite WAL & PG 兼容）
│   │   ├── models.py            # 7 张核心 ORM 表（含 user_settings 加密 BYOK）
│   │   ├── schemas.py           # Pydantic 请求/响应契约（含 RunCreate / RunRetryRequest / OpsMetricsOut）
│   │   ├── auth.py              # AD 两步 Search+Bind / Mock 开关 / HttpOnly JWT Cookie
│   │   ├── profiles.py          # 风格实验预设包加载器（读取 plugins/<profile_id>/skills/**/SKILL.md）
│   │   ├── seed_elements.py     # 6 个预置只读图元种子初始化
│   │   ├── storage.py           # 本地 SSD /data/work 与 NAS .tmp+rename 原子写入、.context 快照
│   │   ├── validator.py         # html5lib + 无外链校验 + 多文件内联打包 + 预览 Base64 + 统一 ZIP
│   │   ├── sanitizer.py         # 密钥/Cookie/宿主机路径脱敏器
│   │   ├── run_manager.py       # 单项目 CAS 锁、10 并发/429、单段图元自动匹配、cc_home 隔离、SSE
│   │   └── runners/             # BaseAgentRunner、cc_cli.py、dsh_cli.py、dsh_gateway.py
│   ├── tests/test_mvp_suite.py  # 自动化测试套件
│   └── requirements.txt
├── frontend/src/
│   ├── api.ts / App.tsx / types.ts / themes.ts
│   └── components/
│       ├── LoginPage.tsx / TopBar.tsx / ProjectSidebar.tsx / StudioRailAndNav.tsx
│       ├── PreviewCanvas.tsx      # iframe sandbox="allow-scripts allow-forms" + 工具栏 + 导出 ZIP
│       ├── ChatTracePane.tsx      # 对话流 + 所用图元留痕(一键剔除重跑) + Focus 结果卡 + TraceCard.tsx
│       ├── ElementLibraryModal.tsx# 图元库管理 & 可折叠手动点选区（发送自动清空）
│       ├── VoiceRecorder.tsx      # Web Audio 16kHz 单声道 WAV 录制追加回填
│       ├── ApiKeyModal.tsx        # 个人 BYOK 加密配置（仅显示掩码）+ 锁定模型说明
│       ├── ImportHtmlModal.tsx / ModelConfigModal.tsx
├── plugins/                     # 只读风格插件包目录（按 --plugin-dir 挂载）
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
├── Dockerfile / docker-compose.yml / .env.example / .gitignore
```

### 1.3 系统架构与并发/重启兜底设计（`PF-002, PF-004`）

```mermaid
flowchart TD
    subgraph Client["浏览器端（React Client · Nginx HTTPS）"]
        UI["自适应双栏工作台\n默认折叠图元区 + 图元留痕剔除重跑 + Focus结果卡"]
        Voice["Web Audio 16kHz WAV\n≤60s / ≤10MB 追加回填"]
        Preview["隔离沙箱预览器\nsandbox=allow-scripts allow-forms"]
        SSEClient["SSE 客户端\nafterSeq 断线补推 + 4类Trace卡片"]
    end

    subgraph Backend["FastAPI 单容器（Docker Compose）"]
        Auth["Auth & BYOK 服务\nAD Search+Bind / UserSettings Fernet 加密"]
        WS["Workspace & Version 服务\n.tmp+rename 原子落盘"]
        Elem["Shared Elements 服务\nSHA-256 Blob + 软删除"]
        TaskMgr["Task 协调与单段直出\nCAS互斥锁 + 10并发/429 + 自动匹配 + lifespan清理"]
        ExportSvc["多文件内联 & 统一 ZIP 打包\nBase64 内联 + ./assets/ 打包"]
        ASRProxy["ASR 代理\n直传 WAV 内存转写即毁"]
        Streamer["SSE Streamer\nrun_events 补推与实时流"]
    end

    subgraph Infra["宿主机本地 + 共享 NAS + 内网服务"]
        LDAP["公司 AD LDAP"]
        DB["本地 DB\n开发: SQLite WAL / 生产: PG"]
        WorkDir["宿主机 SSD 工作区 & HOME\n/data/work/{uid}/{pid}/ & /data/cc_home/{uid}/"]
        NAS["共享 NAS 挂载\n/mnt/nas/req-platform/"]
        Plugins["只读风格插件库\n/app/plugins/{profile_id}"]
        Runner["Claude Code CLI 子进程\n锁定 Sonnet + 用户 BYOK + --plugin-dir"]
        GW["New API 网关\nAnthropic 兼容协议"]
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

---

## 2. 数据库设计（SQLAlchemy 2.0 统一适配 SQLite WAL / PostgreSQL）

> **兼容性规范**：避免使用方言专属类型；JSON 列统一用 `sqlalchemy.JSON` / `Text` JSON 序列化；主键用 `String(40)`；时间统一存 UTC `DateTime(timezone=True)`；SQLite 启动时开启 `PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;`。

### 2.0 实体关系图（ER Diagram）

```mermaid
erDiagram
    user_settings ||--o{ projects : "owner_ldap 归属"
    user_settings ||--o{ runs : "user_ldap 发起"
    projects ||--o{ project_versions : "CASCADE 1:N"
    projects ||--o{ runs : "CASCADE 1:N"
    runs ||--o{ run_events : "CASCADE 1:N"
    runs |o--o| project_versions : "产出 run_id"
    elements }o--o{ runs : "element_ids 逻辑引用"

    projects {
        string id PK
        string owner_ldap
        string name
        string session_id
        int current_version
        int baseline_version
        boolean is_running
        string active_run_id
        datetime updated_at
    }
    project_versions {
        string id PK
        string project_id FK
        int version_num UK
        int parent_version
        string nas_path
        text referenced_hashes
        string run_id
        string prompt_summary
    }
    runs {
        string id PK
        string project_id FK
        string user_ldap
        text prompt
        text element_ids
        text element_snapshots_json
        int baseline_version
        int result_version
        string status
        string error_code
    }
    run_events {
        int id PK
        string run_id FK
        int seq UK
        string card_type
        text payload_json
    }
    elements {
        string id PK
        string name
        string category
        string image_hash
        string nas_image_path
        string creator_ldap
        int version
        boolean is_deleted
        boolean is_preset
    }
    user_settings {
        string user_ldap PK
        text api_key_encrypted
        string api_key_masked
        datetime updated_at
    }
    model_configs {
        int id PK
        string engine_type
        string protocol
        string model_name
        string gateway_base_url
        int timeout_seconds
    }
```

### 表 1：`projects`（个人项目元数据）
| 字段名 | 类型 | 约束 | 说明 |
| :--- | :--- | :--- | :--- |
| `id` | `String(40)` | PK | 服务端生成 UUID（`prj_*`，兼作目录名） |
| `owner_ldap` | `String(64)` | NOT NULL, INDEX | 所属 LDAP 用户 ID（`sAMAccountName`） |
| `name` | `String(120)` | NOT NULL | 项目名称（接口校验 1–80 字符） |
| `session_id` | `String(80)` | NULL | Agent 会话 ID（按项目留痕复用） |
| `current_version` | `Integer` | NOT NULL, DEFAULT `0` | 最近一次成功产出的默认展示版本号（即业务口径 `active_version`，`0` 为未生成） |
| `baseline_version` | `Integer` | NOT NULL, DEFAULT `0` | 当前项目基线版本号；前端 Focus 态默认随交互切换并在提交新 Turn 时显式传 `base_version`，刷新默认回显 `current_version` |
| `is_running` | `Boolean` | NOT NULL, DEFAULT `False` | 项目互斥锁（运行中禁删、禁重复提交） |
| `active_run_id` | `String(40)` | NULL | 当前运行中的 Turn ID（空闲时为 `NULL`） |
| `created_at` | `DateTime` | NOT NULL | 创建时间（UTC） |
| `updated_at` | `DateTime` | NOT NULL, INDEX | 最近更新时间 |

### 表 2：`project_versions`（Append-Only 单调递增版本与血缘）
| 字段名 | 类型 | 约束 | 说明 |
| :--- | :--- | :--- | :--- |
| `id` | `String(36)` | PK | 版本 UUID |
| `project_id` | `String(36)` | NOT NULL, FK -> `projects.id` | 所属项目 ID |
| `version_num` | `Integer` | NOT NULL | Append-Only 单调递增版本号 `Vn`（联合唯一 `(project_id, version_num)`） |
| `parent_version` | `Integer` | NOT NULL, DEFAULT `0` | 血缘基线版本号 `Vk`（首版为 `0`） |
| `nas_path` | `String(512)` | NOT NULL | NAS 版本快照相对路径，如 `versions/v1/index.html` |
| `referenced_hashes` | `JSON` | NOT NULL | 本版 HTML 实际引用的图元图片 `sha256` 数组 |
| `run_id` | `String(36)` | NOT NULL | 产出该版本的 Turn ID |
| `created_at` | `DateTime` | NOT NULL | 落盘时间 |

### 表 3：`runs`（Turn 对话轮次表，与 `Vn` 分离）
| 字段名 | 类型 | 约束 | 说明 |
| :--- | :--- | :--- | :--- |
| `id` | `String(36)` | PK | Turn 任务 UUID（`run_id`） |
| `project_id` | `String(36)` | NOT NULL, INDEX | 所属项目 ID |
| `user_ldap` | `String(128)` | NOT NULL | 发起人 LDAP ID |
| `prompt` | `Text` | NOT NULL | 本轮指令（≤ 5000 字） |
| `element_ids` | `JSON`（Text 存储） | NOT NULL | 本轮手选或自动匹配命中的图元 ID 列表（≤ 12 个） |
| `element_snapshots_json` | `JSON`（Text 存储） | NOT NULL | 本轮图元展示快照及来源标记（`auto_matched: bool`，供对话留痕与一键剔除重跑） |
| `status` | `String(24)` | NOT NULL | `running` / `validating` / `success` / `failed` / `timeout` / `cancelled` |
| `baseline_version` | `Integer` | NOT NULL | 本轮启动前 Focus 的基线版本号 `Vk`（API 传参 `base_version`） |
| `result_version` | `Integer` | NULL | 校验通过后产出的 `Vn`；**失败/超时/重启中断/主动中止恒为 `NULL`，不占版本号** |
| `error_code` | `String(64)` | NULL | 如 `AGENT_TIMEOUT` / `GATEWAY_ERROR` / `ARTIFACT_INVALID` / `SERVER_RESTARTED` |
| `error_message_safe` | `Text` | NULL | 脱敏后可读错误说明 |
| `created_at` | `DateTime` | NOT NULL | 启动时间 |
| `finished_at` | `DateTime` | NULL | 结束时间 |

### 表 4：`run_events`（Trace 与流式事件持久化）
| 字段名 | 类型 | 约束 | 说明 |
| :--- | :--- | :--- | :--- |
| `id` | `Integer` | PK AUTOINCREMENT | 自增主键 |
| `run_id` | `String(40)` | NOT NULL, FK -> `runs.id` | 所属 Turn 任务 ID |
| `seq` | `Integer` | NOT NULL | 任务内严格递增序号（联合唯一 `(run_id, seq)`） |
| `card_type` | `String(24)` | NOT NULL | `thinking` / `read` / `edit` / `validate` |
| `payload_json` | `Text` | NOT NULL | 符合 `StandardTraceEvent` 且已脱敏的 JSON |
| `created_at` | `DateTime` | NOT NULL | 产生时间戳 |

### 表 5：`elements`（LDAP 全员共享图元库）
| 字段名 | 类型 | 约束 | 说明 |
| :--- | :--- | :--- | :--- |
| `id` | `String(40)` | PK | 图元 ID（预置图元含 6 个只读种子） |
| `name` | `String(120)` | NOT NULL | 图元名称（接口校验 1–60 字符） |
| `category` | `String(48)` | NOT NULL | 分类：`search` / `filter` / `table` / `detail` / `form` / `feedback` / `other` |
| `purpose` | `Text` | NOT NULL, DEFAULT `''` | 用途与适用场景 |
| `behavior` | `Text` | NOT NULL, DEFAULT `''` | 交互行为与限制 |
| `image_hash` | `String(64)` | NOT NULL, INDEX | 图片 SHA-256 哈希 |
| `nas_image_path` | `String(512)` | NOT NULL | NAS 共享池 PNG/图片相对路径 |
| `version` | `Integer` | NOT NULL, DEFAULT `1` | 乐观锁版本号 |
| `creator_ldap` | `String(64)` | NOT NULL, INDEX | 创建人 LDAP ID；系统预置为 `'system'` |
| `is_deleted` | `Boolean` | NOT NULL, DEFAULT `False` | 软删除标记 |
| `is_preset` | `Boolean` | NOT NULL, DEFAULT `False` | 预置只读标记 |
| `created_at` | `DateTime` | NOT NULL | 创建时间 |
| `updated_at` | `DateTime` | NOT NULL | 更新时间 |

### 表 6：`model_configs`（服务端全局引擎与超时配置）
| 字段名 | 类型 | 约束 | 说明 |
| :--- | :--- | :--- | :--- |
| `id` | `Integer` | PK | 固定单行配置（`id=1`） |
| `engine_type` | `String(32)` | NOT NULL | 引擎类型：`cc_cli`（主力）/ `dsh_cli` / `dsh_gateway` |
| `model_name` | `String(120)` | NOT NULL | 运行时由 `LOCKED_MODEL_ID` 强锁定（生产为 **Claude Sonnet**），前端禁切换 |
| `gateway_base_url` | `String(256)` | NOT NULL | 内网 LLM 网关地址（由环境变量注入默认，不存明文密钥） |
| `timeout_seconds` | `Integer` | NOT NULL, DEFAULT `600` | 单任务可配硬超时阈值（`15–3600` 秒） |
| `updated_at` | `DateTime` | NOT NULL | 更新时间 |

### 表 7：`user_settings`（用户级 BYOK 加密密钥）
| 字段名 | 类型 | 约束 | 说明 |
| :--- | :--- | :--- | :--- |
| `user_ldap` | `String(128)` | PK | 所属 LDAP 用户 ID（严禁跨用户读写） |
| `api_key_encrypted` | `Text` | NOT NULL | 使用服务端 `KEY_ENCRYPTION_SECRET` 做 **Fernet** 对称加密后的密文 |
| `api_key_masked` | `String(32)` | NOT NULL | 脱敏显示掩码（如 `sk-****1234`），前端仅展示此字段、永不回显明文 |
| `updated_at` | `DateTime` | NOT NULL | 最近更新时间（UTC） |

---

## 3. 文件系统、NAS 隔离与图元统一引用设计（Gate 2 · `PF-001, PF-005`）

### 3.1 本地跑盘 + NAS 原子持久化目录布局

```text
# 1. 宿主机本地 SSD 工作区（供 Agent 低延迟读写，锁定 cwd；Windows 开发映射到 ./data/work/）
/data/work/{user_ldap}/{project_uuid}/
├── index.html                          # 执行前从 NAS 同步基线 Vk 覆盖；执行后校验
└── .context/elements/                  # 本轮任务启动前生成的只读图元快照
    ├── manifest.json                   # 图元名称、用途、交互说明与引用映射清单
    └── {sha256}.{ext}                  # 本轮点选图元的图片拷贝

# 2. 共享 NAS 持久化目录（独立于用户/会话目录；Windows 开发映射到 ./data/nas/）
/mnt/nas/req-platform/
├── shared-elements/blobs/
│   └── {sha256}.{ext}                  # 按 Hash 不可变存储的共享图元图片池（先写 .tmp 再 rename）
└── workspaces/{user_ldap}/{project_uuid}/
    └── versions/
        ├── v1/index.html               # 校验通过后先写 .tmp + fsync 再 rename 原子落盘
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
    success --> [*]: .tmp+fsync+rename 写 NAS vN，更新 active_version=N，释放互斥锁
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

- **BYOK 注入、个人 `cc_home` 隔离与平台锁定 Claude Sonnet**：
  - 每次执行前，后端根据 `user_ldap` 从 `user_settings` 读取并使用 `KEY_ENCRYPTION_SECRET` 解密其个人 BYOK Key，为该用户自动准备独立目录 `HOME=/data/cc_home/{user_ldap}` 并通过子进程环境安全注入 `ANTHROPIC_BASE_URL`（网关地址）与 `ANTHROPIC_AUTH_TOKEN`（个人密钥），日志/Trace 自动打码脱敏；
  - 无头流式调用参数强制传 `--model $LOCKED_MODEL_ID`（平台级锁定 **Claude Sonnet**，原生支持 Vision），`claude -p --output-format stream-json --verbose ...`，锁定 `cwd` 至 `/data/work/{uid}/{pid}/`；
  - **风格插件包挂载（`--plugin-dir`）**：根据请求 `profile_id`（`clinical-dark` / `industrial-light` / `standard-balanced`）读取只读 `/app/plugins/<profile_id>` 并挂载 `--plugin-dir` 与对应 `SKILL.md` 规范。
- **单段图元自动直用与多文件内联打包**：
  - 提交生成时若用户未在折叠区手动点选且 `auto_match_elements=True`，后端直接按关键词/分类匹配 `elements` 表相关图元，与手选分支统一生成 `.context/elements/manifest.json` + 图片快照后直入 `running`（无中间弹窗等待）；
  - 结果快照记入 `runs.element_snapshots_json`（标明 `auto_matched: true/false`），前端在消息气泡下展示留痕并支持勾选剔除后调用 `POST /api/runs/{run_id}/retry`（`{ exclude_element_ids }`）在原基线上重跑；
  - 允许 Agent 在复杂页面拆写多个本地 CSS/JS/HTML 模块文件防单次输出截断，退出后由 `validator.py` 自动合并内联为单文件并做 `html5lib` 与外链校验（`≤ 10 MB`）。
- **工具白名单（【待定 · 待 M0 实测固化】）**：初步安全假设为默认禁用 `Bash/Shell` 与联网工具、仅开放工作区读写工具（如 `--allowedTools Read,Write,Edit,Glob,Grep`）；**具体禁用边界与可用/可配工具清单目前均属待定状态**，须在 M0 内网 Linux 实验 ② 实测验证后固化至本节及 `.env`（`AGENT_ALLOWED_TOOLS`），并同步全套文档升版至 `v1.0`。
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
# 【待定】M0 实验 ② 实测后填入固化工具白名单，回填本文档 4.1 节并作为 AC-17 核对依据
AGENT_ALLOWED_TOOLS=<pending-m0-experiment>

# 内网 ASR 服务（OpenAI 兼容一次性转写接口）
ASR_BASE_URL=http://<asr-host>:9998
ASR_MODEL=paraformer-large-asr-zh
```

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

> **兼容扩展接口**：后端另保留 `POST /api/projects/{id}/import-html`（导入既有离线 HTML 为 `V1`）、`POST /api/projects/{id}/baseline` 及本地联调兼容 `GET/PUT/POST /api/config/model`（生产启用 `REQUIRE_BYOK=true` 与 `LOCKED_MODEL_ID` 时受锁模型策略约束）。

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

## 6. M0 技术实验清单（30 分钟实测锁定参数）

1. **实验 ① · Claude CLI + New API（锁定 Sonnet + BYOK）连通与流式格式**：在内网 Linux 容器内设置独立 `HOME=/data/cc_home/{user_ldap}`，注入 `ANTHROPIC_BASE_URL` / 个人 `ANTHROPIC_AUTH_TOKEN` 与 `--model $LOCKED_MODEL_ID`，跑通 `claude -p --output-format stream-json --verbose` 并核对 NDJSON 事件字段与耗时。
2. **实验 ② · Claude CLI 可用/可配工具白名单 & `--plugin-dir` 挂载验证（输出并固化 `AGENT_ALLOWED_TOOLS`）**：实测验证“禁用 `Bash`/`WebSearch`/`WebFetch`、仅开放工作区读写（`Read,Write,Edit,Glob,Grep`）+ 只读 `--plugin-dir /app/plugins/<profile_id>`”的可行性及 `cc_home` 多用户并发不串会话，将实测确立的工具清单回填本文档 4.1 节与 `.env`（作为 `AC-17` 验收对比依据，并同步全套文档升 `v1.0`）。
3. **实验 ③ · 锁定 Sonnet 的 Vision 看图与全内联通过率**：用 1 张图元图片 + 3 条典型原型需求，验证锁定 Claude Sonnet 在看图与多文件自动内联通过 `html5lib` + 无外链校验下的耗时与稳定度。
4. **实验 ④ · 内网 ASR `/ready` 验通**：curl 调通 `{ASR_BASE_URL}/ready` 与 `/v1/audio/transcriptions`（`paraformer-large-asr-zh`），确认 16kHz 单声道 WAV 转写正常。
