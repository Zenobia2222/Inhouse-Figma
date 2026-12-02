# AI 交互原型工作台（智能交互需求管理平台）Design Specification（v0.9 冻结版）

> **版本与状态**：v0.9 冻结版（2026-12-02 · 含 Mentor Pivot：BYOK 锁 Sonnet + MCP 两段式 `AskUserQuestion` 确认，工具白名单待 M0 实测回填后全套升 v1.0）  
> **上游需求与规格**：[01-Phase1-云文档审阅版.md](file:///E:/GHK/Code/RequirementPlatform/docs/01-Phase1-云文档审阅版.md)（v0.9） / [02-Phase1-详细UserStory.md](file:///E:/GHK/Code/RequirementPlatform/docs/02-Phase1-详细UserStory.md)（v0.9） / [03-Phase1-SFS软件功能规格说明书.md](file:///E:/GHK/Code/RequirementPlatform/docs/03-Phase1-SFS软件功能规格说明书.md)（v0.9，承接 `PF-001 ~ PF-005`）  
> **下游验收与排期**：[05-Phase1-验收标准与测试清单.md](file:///E:/GHK/Code/RequirementPlatform/docs/05-Phase1-验收标准与测试清单.md)（v0.9，`AC-01 ~ AC-23`） / [06-Phase1-Milestones与开发排期.md](file:///E:/GHK/Code/RequirementPlatform/docs/06-Phase1-Milestones与开发排期.md)（v0.9）  
> **职责定位**：定义技术栈、单仓拓扑、SQLAlchemy 数据库（7 张核心表）、NAS/SSD 文件存储、只读图元 MCP、Claude Code 无头封装（BYOK 锁 Sonnet）、16kHz WAV 语音转写与 REST/SSE 契约。

---

## 1. 技术栈定型、单仓拓扑与部署架构

### 1.1 技术栈与运行环境定型

| 层级 | 本地开发（Windows 离线/Mock 联调） | 生产部署（单台 Linux 宿主机） | 工程规范 |
| :--- | :--- | :--- | :--- |
| **仓库形态** | 单仓 Monorepo（`backend/` + `frontend/` + `deploy/`） | 同左，Docker Compose 一键编排 | 同仓联调，统一 `.env.example` |
| **前端** | **React 18** + TypeScript + Vite | 静态构建产物由 Nginx 托管 | 复用 `v0.0.5.html` 的 `PreviewRuntime` 沙箱内核，画布全量自适应窗口 |
| **后端** | **FastAPI**（Python 3.11+，`asyncio` 进程内调度） | 同左（容器内预装 Node 20 + Claude CLI） | 路径统一使用 `pathlib.Path`，跨平台兼容 Win/Linux |
| **数据库** | 宿主机本地 SSD **SQLite（WAL 模式）** | 宿主机 **PostgreSQL**（同机 Compose） | **SQLAlchemy 2.0** 统一通过 `DATABASE_URL` 适配；**严禁将 SQLite 放 NAS** |
| **持久化存储** | 本地模拟目录 `./data/nas/` | 挂载公司网盘 **NAS**（`/mnt/nas/req-platform/`） | 本地 SSD 跑盘（`/data/work/`）→ 校验通过后 `.tmp`+`rename` 原子同步 NAS |
| **AI 引擎层** | Mock Runner / 离线骨架联调（New API 实测在内网 Linux） | 容器内 `claude` CLI + **New API** | `BaseAgentRunner` 抽象（锁定 **Claude Sonnet**，注入用户 BYOK Key，挂载 `elements_mcp`，预留 DSH Adapter） |
| **认证与语音** | LDAP 直连 / 本地 `.env` Mock 开关 + `localhost` HTTPS | AD LDAP Search+Bind + 内网 **Nginx HTTPS** + 内网 **ASR** | JWT 存 `HttpOnly` Cookie；前端 Web Audio 直出 **16kHz PCM16 WAV** |

### 1.2 单仓 Monorepo 目录结构

```text
RequirementPlatform/
├── backend/
│   ├── app/
│   │   ├── main.py              # FastAPI 入口 + lifespan 僵尸任务清理
│   │   ├── config.py            # Pydantic Settings（读取 .env、Fernet 密钥、LOCKED_SONNET_MODEL）
│   │   ├── db.py                # SQLAlchemy 2.0 Engine / Session（SQLite WAL & PG 兼容）
│   │   ├── models.py            # 7 张核心 ORM 表（含 user_settings 加密 BYOK）
│   │   ├── auth/                # LDAP Search+Bind、JWT Cookie、用户 BYOK Key Fernet 加密托管
│   │   ├── projects/            # Workspace CRUD、NAS 原子同步、Preview Base64 & ZIP 打包
│   │   ├── elements/            # 共享图元库 CRUD、6 预置初始化、SHA-256 Blob 存储
│   │   ├── mcp/
│   │   │   └── elements_mcp.py  # 只读 stdio MCP Server（el_search_elements / el_propose_elements）
│   │   ├── runner/              # BaseAgentRunner、ClaudeCodeRunner、DshRunnerStub、工具白名单
│   │   ├── runs/                # 两段式编排、并发上限 10（超限 429）、180s 硬超时、校验器、SSE
│   │   └── asr/                 # 内网 OpenAI 兼容 /v1/audio/transcriptions 代理
│   └── pyproject.toml
├── frontend/
│   ├── src/
│   │   ├── api/                 # Fetch + EventSource (afterSeq) 封装
│   │   ├── components/
│   │   │   ├── LoginPage.tsx
│   │   │   ├── ProjectSidebar.tsx
│   │   │   ├── SandboxPreview.tsx   # iframe sandbox="allow-scripts allow-forms" + 工具栏
│   │   │   ├── ElementBar.tsx       # 默认折叠：可展开手动覆盖 + 共享图元库管理抽屉
│   │   │   ├── ChatTimeline.tsx     # 对话流 + AskUserQuestion 确认卡 + 结果卡片(Focus即基线) + Trace 卡片
│   │   │   ├── VoiceRecorder.tsx    # Web Audio 16kHz 单声道 WAV 录制组件
│   │   │   └── ApiKeyModal.tsx      # 个人 BYOK 加密配置（仅显示掩码）+ 锁定 Claude Sonnet 说明
│   └── package.json
├── deploy/
│   ├── Dockerfile               # Python 3.11 + Node 20 + @anthropic-ai/claude-code
│   ├── docker-compose.yml       # app + postgres + nginx（挂载本地 /data/work 与 NAS）
│   └── nginx.conf               # 统一 HTTPS 终结、SSE proxy_buffering off、同源转发
└── .env.example
```

### 1.3 系统架构与并发/重启兜底设计（`PF-002, PF-004`）

```mermaid
flowchart TD
    subgraph Client["浏览器端（React Client · Nginx HTTPS）"]
        UI["自适应双栏工作台\n默认折叠图元区 + AskUserQuestion 确认卡 + Focus结果卡"]
        Voice["Web Audio 16kHz WAV\n≤60s / ≤10MB 追加回填"]
        Preview["隔离沙箱预览器\nsandbox=allow-scripts allow-forms"]
        SSEClient["SSE 客户端\nafterSeq 断线补推 + ask_user/Trace 卡片"]
    end

    subgraph Backend["FastAPI 单容器（Docker Compose）"]
        Auth["Auth & BYOK 服务\nLDAP Search+Bind / UserSettings Fernet 加密"]
        WS["Workspace & Version 服务\n.tmp+rename 原子落盘"]
        Elem["Shared Elements 服务\nSHA-256 Blob + 软删除"]
        TaskMgr["Task 协调与两段式并发控制\n单项目互斥 + 全局上限10(429) + awaiting_confirm释放槽位"]
        ExportSvc["预览内联 & 统一 ZIP 打包\nBase64 内联 + ./assets/ 打包"]
        ASRProxy["ASR 代理\n直传 WAV 内存转写即毁"]
        Streamer["SSE Streamer\nrun_events 补推与实时流"]
    end

    subgraph Infra["宿主机本地 + 共享 NAS + 内网服务"]
        LDAP["公司 AD LDAP"]
        DB["本地 DB\n开发: SQLite WAL / 生产: PG"]
        WorkDir["宿主机本地工作区\n/data/work/{uid}/{pid}/"]
        NAS["共享 NAS 挂载\n/mnt/nas/req-platform/"]
        MCP["elements_mcp.py (stdio)\nLevel 1 文本摘要只读检索"]
        Runner["Claude Code CLI 子进程\n锁定 Sonnet + 注入用户 BYOK Key"]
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
    MCP <--> DB
    Runner --> MCP
    Runner --> GW
    TaskMgr --> Streamer
    Streamer --> DB
```

- **进程内并发与重启兜底（Gate 4）**：
  - **两段式非阻塞并发控制**：`projects.is_running` 单项目互斥锁 + 全局并发上限 `MAX_CONCURRENT_RUNS=10`（非阻塞槽位控制，最多 10 个并发 Claude Code 子进程；达到上限时新请求直接快速返回 `429 TOO_MANY_REQUESTS` 提示“当前并发请求过多，请稍后重试”，不排队、不挂起 HTTP 连接、不占版本号）。
  - **`awaiting_confirm` 主动释放并发槽**：当 Phase 1（`searching`）发现候选图元并落库 `runs.status = 'awaiting_confirm'` 后，子进程立即退出并**释放全局并发槽位**（但保留 `projects.is_running = True` 项目锁防同项目误提交），绝不挂住进程等用户点击；用户点「确认并生成」触发 Phase 2 时重新申请全局并发槽（若此时满 10 并发则返回 `429` 并完整保留 `awaiting_confirm` 卡片供稍后重点）。
  - **服务重启僵尸任务清理**：FastAPI `lifespan` 启动时**仅扫描** `runs.status IN ('searching', 'running', 'validating')` 的残留任务，统一标为 `failed`（`error_code = 'SERVER_RESTARTED'`，提示“服务重启导致中断，已自动保留上一版”）、写入终止 `run_events`、释放 `projects.is_running = False` 并用 `base_version` 还原本地工作区；**处于 `awaiting_confirm` 的等待确认任务有意保留**，重启后用户仍可直接点确认续跑。

---

## 2. 数据库设计（SQLAlchemy 2.0 统一适配 SQLite WAL / PostgreSQL）

> **兼容性规范**：避免使用方言专属类型；JSON 列统一用 `sqlalchemy.JSON`；主键用 `String(36)`；时间统一存 UTC `DateTime(timezone=True)`；SQLite 启动时开启 `PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;`。

### 表 1：`projects`（个人项目元数据）
| 字段名 | 类型 | 约束 | 说明 |
| :--- | :--- | :--- | :--- |
| `id` | `String(36)` | PK | 服务端生成 UUID（兼作目录名） |
| `owner_ldap` | `String(128)` | NOT NULL, INDEX | 所属 LDAP 用户 ID（`sAMAccountName`） |
| `name` | `String(80)` | NOT NULL | 项目名称（1–80 字符） |
| `active_version` | `Integer` | NOT NULL, DEFAULT `0` | 最近一次成功产出的默认展示版本号（`0` 为未生成）；**Focus 版本为纯前端临时态不入库**，刷新/重进默认回显 `active_version`，提交新 Turn 时由前端显式传 `base_version` |
| `is_running` | `Boolean` | NOT NULL, DEFAULT `False` | 项目互斥锁（运行中禁删、禁重复提交） |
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
| `attached_element_ids` | `JSON` | NOT NULL | 本轮手选或确认后的图元 ID 列表（≤ 12 个） |
| `proposed_elements_json` | `JSON` | NULL | Phase 1 经 `el_propose_elements` 产出的候选图元及推荐理由（`awaiting_confirm` 态持久化，刷新不丢） |
| `status` | `String(24)` | NOT NULL | `searching` / `awaiting_confirm` / `running` / `validating` / `success` / `failed` / `timeout` / `cancelled` |
| `base_version` | `Integer` | NOT NULL | 本轮启动前 Focus 的基线版本号 `Vk` |
| `result_version` | `Integer` | NULL | 校验通过后产出的 `Vn`；**失败/超时/重启中断/取消确认恒为 `NULL`，不占版本号** |
| `error_code` | `String(64)` | NULL | 如 `AGENT_TIMEOUT` / `GATEWAY_ERROR` / `ARTIFACT_INVALID` / `SERVER_RESTARTED` |
| `error_message_safe` | `String(1000)` | NULL | 脱敏后可读错误说明 |
| `created_at` | `DateTime` | NOT NULL | 启动时间 |
| `finished_at` | `DateTime` | NULL | 结束时间 |

### 表 4：`run_events`（Trace 与流式事件持久化）
| 字段名 | 类型 | 约束 | 说明 |
| :--- | :--- | :--- | :--- |
| `id` | `Integer` | PK AUTOINCREMENT | 自增主键 |
| `run_id` | `String(36)` | NOT NULL | 所属 Turn 任务 ID |
| `seq` | `Integer` | NOT NULL | 任务内严格递增序号（联合唯一 `(run_id, seq)`） |
| `card_type` | `String(24)` | NOT NULL | `thinking` / `read` / `edit` / `validate` / `ask_user` / `error` / `done` |
| `payload_json` | `JSON` | NOT NULL | 符合 `StandardTraceEvent` 且已脱敏的 JSON |
| `created_at` | `DateTime` | NOT NULL | 产生时间戳 |

### 表 5：`shared_elements`（LDAP 全员共享图元库）
| 字段名 | 类型 | 约束 | 说明 |
| :--- | :--- | :--- | :--- |
| `id` | `String(36)` | PK | 图元 ID（预置图元如 `preset-search`） |
| `name` | `String(60)` | NOT NULL | 图元名称（1–60 字符） |
| `category` | `String(32)` | NOT NULL | 分类：`search` / `filter` / `table` / `detail` / `form` / `feedback` / `other` |
| `purpose` | `String(600)` | NOT NULL | 用途与适用场景 |
| `behavior` | `String(600)` | NOT NULL, DEFAULT `''` | 交互行为与限制 |
| `image_hash` | `String(64)` | NULL | 图片 SHA-256 哈希（可选） |
| `image_ext` | `String(8)` | NULL | `png` / `jpg` / `webp` |
| `version` | `Integer` | NOT NULL, DEFAULT `1` | 乐观锁版本号 |
| `creator_ldap` | `String(128)` | NOT NULL | 创建人 LDAP ID；系统预置为 `'system'` |
| `is_deleted` | `Boolean` | NOT NULL, DEFAULT `False` | 软删除标记 |
| `created_at` | `DateTime` | NOT NULL | 创建时间 |
| `updated_at` | `DateTime` | NOT NULL | 更新时间 |

### 表 6：`system_config`（服务端全局引擎与锁模型配置）
| 字段名 | 类型 | 约束 | 说明 |
| :--- | :--- | :--- | :--- |
| `key` | `String(64)` | PK | 配置键：`engine_type`（`claude_code` / `dsh`）、`locked_model_id`（锁定 **Claude Sonnet**，普通用户只读）、`task_timeout_sec` |
| `value_json` | `JSON` | NOT NULL | 配置值（模型网关密钥不在全局配置表存储，见 `user_settings`） |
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

---

## 4. 引擎封装、鉴权、ASR 与导出机制

### 4.1 任务状态机与 `BaseAgentRunner`（Gate 3 · `PF-002, PF-003`）

```mermaid
stateDiagram-v2
    [*] --> searching: 默认无手选提交（占并发槽 ≤10，满额直接429，同步 Vk）
    [*] --> running: 已手动点选图元提交（跳过探查，占并发槽 ≤10，按需快照）
    searching --> awaiting_confirm: Agent 调用 el_propose_elements（立即释放并发槽，保项目锁）
    searching --> running: 查库无匹配图元（无缝直通生成）
    searching --> failed: 探查异常 / 网关报错 / 服务重启清理
    searching --> timeout: 达到可配硬超时（proc.kill()）
    awaiting_confirm --> running: 用户点「确认并生成」（重新占并发槽 ≤10/429，Level 2 按需快照）
    awaiting_confirm --> cancelled: 用户点「取消本轮」（result_version=NULL，释放项目锁）
    running --> validating: Claude Code 正常退出
    running --> failed: 进程崩溃 / 网关报错 / 服务重启清理
    running --> timeout: 达到可配硬超时（proc.kill()）
    validating --> success: HTML 合法且无外部 HTTP/HTTPS 依赖
    validating --> failed: 产物缺失、语法错误或检出外链标签
    success --> [*]: .tmp+fsync+rename 写 NAS vN，更新 active_version=N，释放互斥锁
    failed --> [*]: result_version=NULL，用 Vk 还原本地 workdir，释放互斥锁
    timeout --> [*]: result_version=NULL，用 Vk 还原本地 workdir，释放互斥锁
    cancelled --> [*]: result_version=NULL，用 Vk 还原本地 workdir，释放互斥锁
```

- **BYOK 注入与平台锁定 Claude Sonnet**：
  - 每次执行前，后端根据 `user_ldap` 从 `user_settings` 读取并使用 `KEY_ENCRYPTION_SECRET` 解密其个人 BYOK Key，通过子进程环境安全注入：`ANTHROPIC_BASE_URL`（网关地址）与 `ANTHROPIC_AUTH_TOKEN`（个人密钥），日志/Trace 自动打码脱敏；
  - 无头流式调用参数强制传 `--model $LOCKED_SONNET_MODEL`（平台级锁定 **Claude Sonnet**，原生支持 Vision），`claude -p --output-format stream-json --verbose ...`，锁定 `cwd` 至 `/data/work/{uid}/{pid}/`；
  - **「1 轮上文 : 1 个结果」**：每轮传入 System Prompt（全内联无 CDN + `./assets/{hash}.{ext}` 引用规范）+ 当前本地 `index.html`（基线 `Vk`）+ `.context/elements/manifest.json` + 本轮指令；不强依赖 `--resume` 长会话，避免无头 `AskUserQuestion` 挂起。
- **MCP 渐进式图元发现与两段式按需水合（`elements_mcp.py`）**：
  - **Level 1 文本探索（Phase 1 · `searching`）**：通过 `--mcp-config` 挂载本地只读 stdio MCP `elements_mcp.py`，仅暴露两个前缀工具：
    1. `el_search_elements(query, category?, detail_level="summary")`：按关键词/分类检索 `shared_elements`，仅返回轻量文本字段（`id, name, category, purpose, behavior, has_image`），避免一次性塞入大量图元图片浪费 Token；
    2. `el_propose_elements(proposals: [{ element_id, reason }])`：结构化 `AskUserQuestion` 交接工具，将候选推荐写入 `runs.proposed_elements_json` 并立即结束 Phase 1，置 `runs.status = 'awaiting_confirm'`、推送 `card_type = 'ask_user'` 并释放全局并发槽；
  - **Level 2 按需水合（Phase 2 · `running`）**：用户确认选中图元触发 `POST /api/runs/{run_id}/confirm-elements` 后，后端才将**确认通过的图元**图片与说明快照写入 `.context/elements/`，再拉起 Sonnet 生成代码。
- **工具白名单（【待定 · 待 M0 实测固化】）**：初步安全假设为默认禁用 `Bash/Shell` 与联网工具、仅开放工作区文件读写工具及只读图元 MCP（`mcp__elements__el_search_elements`, `mcp__elements__el_propose_elements`）；**具体禁用边界与可用/可配工具清单目前均属待定状态**，须在 M0 内网 Linux 实验 ② 实测验证后固化至本节及 `.env`（`AGENT_ALLOWED_TOOLS`），并同步全套文档升版至 `v1.0`。
- **HTML 校验器**：确认 `index.html` 存在、非空、`≤ 10 MB`，经 `html5lib`/`lxml` 语法解析通过，且正则扫描 `<script src>` / `<link href>` / `<img src>` / CSS `url(...)` 不包含 `http://`、`https://`、`//` 外部依赖。

### 4.2 在线预览内联与离线统一 ZIP 导出（`PF-005`）
- **在线预览（`GET .../versions/{ver}/preview`）**：读取 NAS `versions/v{ver}/index.html`，将 `./assets/{hash}.{ext}` 替换为 Base64 Data URI 返回前端 `iframe.srcdoc`（`sandbox="allow-scripts allow-forms"`，宽高 `100%` 自适应窗口，防 401 裂图）。
- **离线统一 ZIP 导出（`GET .../versions/{ver}/export`）**：无论是否引用图元，统一输出 `{project_name}-v{ver}.zip`：
  - `index.html`：直接注入断网 CSP（`default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'none'; base-uri 'none'; form-action 'none'`），保持自适应浏览器窗口，**不套 `srcdoc` 壳**以防本地 `file://` 打开时相对路径 `./assets/` 被同源策略拦截；
  - `assets/{sha256}.{ext}`：打包 `referenced_hashes` 命中的全部图元图片。

### 4.3 LDAP 鉴权与内网 16kHz WAV 语音转写（Gate 5 · `PF-001` / `F4.4`）
- **AD LDAP Search + Bind**：
  1. 先用只读服务账号 `AUTH_LDAP_BIND_DN` + `AUTH_LDAP_BIND_PASSWORD` Bind 到 `AUTH_LDAP_SERVER_URI`；
  2. 在 `AUTH_LDAP_USER_SEARCH_BASE` 下按 `AUTH_LDAP_USER_SEARCH_FILTER`（如 `(sAMAccountName=%(user)s)`）检索用户 DN 及姓名/邮箱属性；
  3. 再用查得的用户 DN + 用户输入密码执行第二次 Bind 校验，通过后签发 HS256 JWT 存入 `HttpOnly; SameSite=Lax` Cookie（开发期 `.env` 设 `AUTH_LDAP_ENABLED=False` 时允许本地 Mock 登录）。
- **语音转文字（`POST /api/asr/transcribe`）**：
  - **零 `ffmpeg` 方案**：前端通过 Web Audio API (`AudioContext` + `ScriptProcessor`/`AudioWorklet`) 在浏览器端直接重采样并封装为 **16kHz 单声道 PCM16 WAV**（限制 `≤ 60s`、`≤ 10 MB`）；
  - 后端检验 LDAP 会话后，在内存中通过 `httpx` / OpenAI SDK 直接 `multipart/form-data` 调用 `{ASR_BASE_URL}/v1/audio/transcriptions`（默认 `model=paraformer-large-asr-zh`，备选 `qwen3-asr-0.6b`，无需 API Key），返回 `{ "text": "..." }`，音频全程不落盘；
  - 前端将识别文字**追加**填入输入框光标/末尾，由用户人工微调后再发送。

### 4.4 `.env.example` 配置模板（脱敏占位符）

```ini
# 应用与数据库（开发: sqlite:///./data/app.db；生产: postgresql+psycopg://user:pass@<db-host>:5432/req_platform）
DATABASE_URL=sqlite:///./data/app.db
WORK_DIR=./data/work
NAS_DIR=./data/nas
JWT_SECRET=replace-with-32byte-random-secret
JWT_EXPIRE_HOURS=24
# Fernet 对称加密主密钥（用于加密用户 BYOK API Key 落 user_settings 表，可用 cryptography.fernet 生成）
KEY_ENCRYPTION_SECRET=replace-with-url-safe-base64-32byte-fernet-key

# 公司 AD LDAP（AUTH_LDAP_ENABLED=False 时启用本地开发 Mock 登录）
AUTH_LDAP_ENABLED=True
AUTH_LDAP_SERVER_URI=ldap://<ldap-host>:389
AUTH_LDAP_BIND_DN=<service-account>@<domain>
AUTH_LDAP_BIND_PASSWORD=<service-account-password>
AUTH_LDAP_USER_SEARCH_BASE=OU=YourOrg,DC=example,DC=com
AUTH_LDAP_USER_SEARCH_FILTER=(sAMAccountName=%(user)s)
AUTH_LDAP_USER_ATTR_MAP_FIRST_NAME=givenName
AUTH_LDAP_USER_ATTR_MAP_LAST_NAME=sn
AUTH_LDAP_USER_ATTR_MAP_EMAIL=mail
LDAP_DOMAIN=example.com

# New API + 锁定 Claude Sonnet（运行时注入用户 BYOK 密钥；以下 TOKEN 仅作 M0 CLI 冒烟测试可选）
ANTHROPIC_BASE_URL=http://<new-api-host>/
LOCKED_SONNET_MODEL=claude-sonnet-4-20250514   # 填内网 New API 网关对应的 Claude Sonnet 模型 ID
ANTHROPIC_AUTH_TOKEN=<optional-only-for-m0-cli-smoke-test>
MAX_CONCURRENT_RUNS=10
TASK_TIMEOUT_SEC=180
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
| **Auth** | `POST /api/auth/login` | `{ username, password }` | `200 { user: { ldap_uid, display_name } }` + Set-Cookie |
| | `POST /api/auth/logout` | — | `200 { ok: true }` |
| | `GET /api/auth/me` | — | `200 { ldap_uid, display_name }` / `401` |
| **BYOK/Config** | `GET /api/user/api-key` | — | `200 { configured, masked_key, locked_model }`（永不返回明文） |
| | `PUT /api/user/api-key` | `{ api_key }` | `200 { configured: true, masked_key, locked_model }` |
| | `DELETE /api/user/api-key` | — | `200 { ok: true }` |
| | `GET /api/config/runtime` | — | `200 { engine_type, locked_model, task_timeout_sec }`（只读运行时参数） |
| **Projects** | `GET /api/projects` | — | `200 { items: Project[] }` |
| | `POST /api/projects` | `{ name }` | `201 { project }` |
| | `PATCH /api/projects/{id}` | `{ name }` | `200 { project }` |
| | `DELETE /api/projects/{id}` | — | `200 { ok: true }` / `409 PROJECT_BUSY` |
| | `GET /api/projects/{id}` | — | `200 { project, versions, active_run, turns }` |
| | `GET /api/projects/{id}/versions/{ver}/preview` | — | `200 text/html`（图元 Base64 临时内联） |
| | `GET /api/projects/{id}/versions/{ver}/export` | — | `200 application/zip`（`index.html` + `assets/`） |
| **Elements** | `GET /api/elements` | `?q=&category=` | `200 { items: SharedElement[] }` |
| | `POST /api/elements` | `multipart/form-data`（字段 + 可选 `image ≤ 5MB`） | `201 { element }` |
| | `PUT /api/elements/{id}` | `multipart/form-data`（仅创建人） | `200 { element }` / `403 FORBIDDEN` |
| | `DELETE /api/elements/{id}` | —（仅创建人软删除） | `200 { ok: true }` / `403 FORBIDDEN` |
| | `GET /api/elements/blobs/{hash}.{ext}` | — | `200 image/*`（LDAP 鉴权 + 强缓存，供图元管理与 `AskUserQuestion` 确认卡展示） |
| **Runs/SSE** | `POST /api/projects/{id}/runs` | `{ prompt, base_version, attached_element_ids: string[] }` | `202 { run_id, base_version, status }` / `400 API_KEY_REQUIRED` / `409 PROJECT_BUSY` / `429 TOO_MANY_REQUESTS` |
| | `POST /api/runs/{run_id}/confirm-elements` | `{ selected_element_ids: string[] }` | `202 { run_id, status: "running" }` / `409 INVALID_STATE` / `429 TOO_MANY_REQUESTS` |
| | `POST /api/runs/{run_id}/cancel` | —（取消处于 `awaiting_confirm` 状态的轮次） | `200 { ok: true }` / `409 INVALID_STATE` |
| | `GET /api/runs/{run_id}/stream` | `?afterSeq=0` | `200 text/event-stream`（补推 + 实时流，含 `ask_user` 确认卡片） |
| | `POST /api/runs/{run_id}/retry` | — | `202 { run_id, base_version }` / `400 API_KEY_REQUIRED` / `409 PROJECT_BUSY` / `429 TOO_MANY_REQUESTS` |
| | `GET /api/runs/{run_id}/error-report` | — | `200 application/json`（脱敏诊断报告） |
| **ASR** | `POST /api/asr/transcribe` | `multipart/form-data`（16kHz WAV `audio ≤ 60s / 10MB`） | `200 { text }` / `400 AUDIO_TOO_LARGE` / `503 ASR_UNAVAILABLE` |

### 5.2 标准 Trace 事件结构（`StandardTraceEvent`）

```json
{
  "run_id": "uuid",
  "seq": 12,
  "card_type": "thinking | read | edit | validate | ask_user | error | done",
  "status": "running | success | error",
  "title": "面向用户的人话摘要",
  "detail": "已脱敏详情（屏蔽 BYOK 密钥/Cookie，宿主机与 NAS 绝对路径替换为 <workspace>/）",
  "proposed_elements": [],
  "duration_ms": 120,
  "version": 2,
  "parent_version": 1,
  "timestamp": "2026-12-02T12:00:00Z"
}
```

---

## 6. M0 技术实验清单（30 分钟实测锁定参数）

1. **实验 ① · Claude CLI + New API（锁定 Sonnet + BYOK）连通与流式格式**：在内网 Linux 生产环境注入 `ANTHROPIC_BASE_URL` / `ANTHROPIC_AUTH_TOKEN`，指定 `--model $LOCKED_SONNET_MODEL`，跑通 `claude -p --output-format stream-json --verbose` 并核对 NDJSON 事件字段与耗时。
2. **实验 ② · Claude CLI 可用/可配工具白名单 & `--mcp-config` 挂载验证（输出并固化 `AGENT_ALLOWED_TOOLS`）**：实测验证“禁用 `Bash`/`WebSearch`/`WebFetch`、仅开放工作区读写 + `--mcp-config` 只读 `elements_mcp.py`（`el_search_elements` / `el_propose_elements`）”的可行性，记录真实工具调用序列，将实测确立的工具清单回填本文档 4.1 节与 `.env`（作为 `AC-17` 验收对比依据，并同步全套文档升 `v1.0`）。
3. **实验 ③ · 锁定 Sonnet 的 Vision 看图与全内联通过率**：用 1 张图元图片 + 3 条典型原型需求，验证锁定 Claude Sonnet 在看图与一次生成通过 `html5lib` + 无外链校验下的耗时与稳定度。
4. **实验 ④ · 内网 ASR `/ready` 验通**：curl 调通 `{ASR_BASE_URL}/ready` 与 `/v1/audio/transcriptions`（`paraformer-large-asr-zh`），确认 16kHz 单声道 WAV 转写正常。
