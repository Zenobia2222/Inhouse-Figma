# 10 · 架构与部署 Handoff

> 本文档面向**接手或协同开发 ProtoForge 的同事**，目标是读完即可：① 理解系统在跑什么、怎么跑；② 独立在一台新 Linux 机器上部署起来；③ 定位到该改代码的具体模块。配置与启动命令的唯一真相源是仓库根目录 [`README.md`](../README.md)，本文档不重复其细节，只补"图"和"为什么"。

---

## 1. 系统是什么

ProtoForge 是一个内网部署的 AI 交互原型生成工作台：产品/交互同事用自然语言描述需求，后端唯一锁定调用 **Claude Code CLI**（`cc_cli`）驱动内网大模型网关，在隔离工作区里生成一份**离线可点击的单文件 HTML 原型**，支持多轮迭代、版本回滚、团队共享图元库、企业 AD 登录与个人 BYOK Key。

**当前锁定的技术选型**（已在代码中硬编码，非可配置项）：
- 引擎：`cc_cli`（`@anthropic-ai/claude-code`）
- 协议：`anthropic-messages`
- 默认模型：由根目录 `.env` 的 `LOCKED_MODEL_ID`（及可选 `DECONSTRUCT_MODEL_ID`）决定；同时支持每位用户在前端个人设置中按需覆写「原型生成」与「拆图元」各自的模型、网关与 Harness 参数
- 工具白名单：默认 `AGENT_ALLOWED_TOOLS`（`Read,Write,Edit,Glob,Grep`），用户可在安全白名单子集内调节，硬禁 Bash/Web

---

## 2. 部署架构图

```mermaid
flowchart TB
    subgraph Client["用户终端"]
        Browser["浏览器单页应用\nReact十九与Vite构建产物"]
    end

    subgraph Server["内网Linux服务器或容器"]
        FastAPI["FastAPI单进程\n统一托管前端静态资源 接口与事件流"]
        CCProc["cc_cli子进程\n无头模式流式输出\n每用户独立HOME隔离"]
        FastAPI -->|启动子进程| CCProc
    end

    subgraph LocalDisk["本机 SSD 低延迟 临时"]
        WorkDir["work 目录 按用户和项目分区\n固定 cwd 保证 resume 可靠"]
        CCHome["cc_home 目录 按用户分区\n凭据与会话缓存隔离"]
    end

    subgraph SharedStorage["企业公盘 NAS CIFS 挂载 持久化"]
        NASVersions["workspaces 按用户和项目分区 versions\n版本快照 不可变"]
        NASAssets["assets elements 按内容哈希命名\n图元资产池 内容寻址 全局共享"]
    end

    subgraph ExternalDeps["外部依赖"]
        PG["PostgreSQL\nprojects / runs / elements\nuser_settings 等 6 表"]
        AD["企业 AD LDAP\nSearch + Bind 两步认证"]
        Gateway["内网 LLM 网关\nLLM_GATEWAY_BASE_URL\n锁定模型 如 uih-as-5.5"]
        ASR["内网 ASR 服务 可选\nOpenAI 兼容语音转写接口"]
    end

    Browser <-->|HTTPS REST 与 SSE| FastAPI
    FastAPI --> PG
    FastAPI -->|Search 加 Bind| AD
    FastAPI -.->|可选 未配置则降级提示| ASR
    CCProc -->|网关地址与认证令牌| Gateway
    CCProc <--> WorkDir
    CCProc --> CCHome
    FastAPI <-->|版本提交与基线同步| NASVersions
    FastAPI <-->|图元落盘与快照复制| NASAssets
    WorkDir -.->|运行前同步基线| NASVersions
```

**两层存储隔离的关键设计**（详见 `backend/app/storage.py`）：
- **本机 SSD**：`cc_cli` 实际运行的固定工作目录，`--resume <session_id>` 依赖路径稳定，NAS 的网络延迟/锁语义不保证满足这一点。
- **NAS 公盘**：版本快照与图元资产的持久化归档，按 `{user_ldap}/{project_id}` 路径隔离（应用层隔离，CIFS 挂载本身通常是 `0777`，文件系统层不隔离）。
- 每次运行前 `sync_baseline_to_workdir()` 把 NAS 基线同步到本机，运行结束后校验通过才 `commit_html_to_nas_version()` 写回 NAS——**NAS 永远只存验证通过的产物**，本机工作区可以是脏的中间态。

---

## 3. 代码模块架构图

```mermaid
flowchart LR
    subgraph API["main.py 接口层"]
        AuthAPI["登录与会话接口"]
        ProjAPI["项目 CRUD 接口"]
        RunAPI["Run 创建 重试 取消 SSE 流接口"]
        VerAPI["版本预览与导出接口"]
        ElemAPI["图元库接口"]
    end

    subgraph Core["核心业务逻辑"]
        Auth["auth.py\nLDAP Search 加 Bind\nJWT Cookie"]
        RunMgr["run_manager.py\nConcurrentRunManager\n并发槽位 SSE 事件总线 孤儿任务恢复"]
        Storage["storage.py\n本机 SSD 与 NAS 路径隔离\n原子写 内容寻址"]
        Validator["validator.py\nHTML 产物校验\n离线打包"]
        Crypto["crypto.py\nFernet BYOK 加密"]
        Sanitizer["sanitizer.py\n日志与错误脱敏"]
    end

    subgraph Runners["runners 目录 Agent 执行引擎"]
        Base["base.py\nAgentRunContext 与 BaseAgentRunner 抽象"]
        CCCli["cc_cli.py\n唯一锁定实现\nclaude CLI 子进程管理"]
    end

    subgraph Data["models.py 与 database.py"]
        Models["SQLAlchemy ORM\nProject Run Element\nProjectVersion UserSetting"]
    end

    AuthAPI --> Auth
    RunAPI --> RunMgr
    VerAPI --> Storage
    VerAPI --> Validator
    ElemAPI --> Storage
    RunMgr --> Storage
    RunMgr --> Runners
    RunMgr --> Models
    Auth --> Models
    Runners --> Base
    CCCli -.->|实现| Base
    Auth -.-> Crypto
    RunMgr -.-> Sanitizer
```

**改代码从哪下手**（按常见诉求）：

| 想做什么 | 看这个文件 |
|---|---|
| 调整 Agent 的系统提示词 / 生成策略 | `runners/cc_cli.py`（`_build_cc_prompt`） |
| 改个人 Harness 可调参数与安全白名单 | `harness.py` + `frontend/src/components/ApiKeyModal.tsx` |
| 改网关模型拉取与连通性测试 | `llm_probe.py` |
| 改设计稿视觉拆图元算法与裁切 | `deconstruct.py` + `frontend/src/components/DesignDeconstructModal.tsx` |
| 改画布可视化点选/拖拽/改字与补丁落盘 | `visual_editor.py` + `frontend/src/utils/visualEditBridge.ts` + `PreviewCanvas.tsx` |
| 改并发控制、超时、SSE 推送格式 | `run_manager.py` |
| 改存储路径规则、原稿骨架采样与隔离边界 | `storage.py` |
| 改 HTML 校验红线、JS 全局桥接与 `node --check` | `validator.py` |
| 改应用日志格式与级别 | `logging_setup.py` + `config.py`（`LOG_LEVEL`） |
| 新增/调整 LDAP 属性映射 | `auth.py`（`_authenticate_real_ldap`） |
| 新增 API 端点 | `main.py` + `schemas.py` |

---

## 4. 核心生成流程（单次 Run 的完整生命周期）

```mermaid
sequenceDiagram
    actor U as 用户浏览器
    participant API as FastAPI主进程
    participant RM as 并发运行管理器
    participant ST as 存储模块
    participant CC as cc_cli子进程
    participant GW as 内网LLM网关
    participant VA as 产物校验模块
    participant NAS as NAS公盘

    U->>API: 提交生成请求 含提示词与可选图元
    API->>RM: 创建并启动Run
    RM->>RM: 检查并发槽位 超限则拒绝
    RM->>RM: 写入Run记录为运行中 立即返回已接受
    RM-)RM: 派生后台任务异步执行 不受请求生命周期影响
    API-->>U: 返回Run编号

    U->>API: 建立事件流连接
    API-->>U: 持续推送执行过程卡片

    Note over RM,ST: 第一步 基线同步
    RM->>ST: 同步基线版本到本机工作区
    ST->>NAS: 读取对应版本快照
    ST-->>RM: 本机工作区已就位

    Note over RM,CC: 第二步 Agent执行 受硬超时限制
    RM->>CC: 启动子进程并传入提示词与模型参数
    CC->>GW: 携带网关地址与认证令牌发起调用
    GW-->>CC: 流式返回思考过程与工具调用
    CC->>CC: 调用写入与编辑工具落盘产物文件
    CC-->>RM: 逐条事件转发为执行过程卡片

    Note over RM,VA: 第三步 产物校验闸门
    RM->>VA: 校验生成的HTML产物
    alt 校验失败或超时或异常
        VA-->>RM: 校验未通过
        RM->>ST: 回滚本机工作区到上一良好版本
        RM->>RM: 标记Run为失败并记录错误原因
    else 校验通过
        VA-->>RM: 校验通过
        RM->>NAS: 提交新版本快照
        RM->>RM: 标记Run为成功并新增版本号
    end

    RM-)API: 释放并发槽位
    U->>API: 请求预览或导出离线包
```

**关键不变量**：
1. **HTTP 请求与任务执行解耦**：`create_run` 立即返回 202，实际执行在 `asyncio.create_task` 里跑，浏览器刷新/断线不会杀死任务（`recover_orphaned_runs` 在进程重启时接管孤儿任务）。
2. **NAS 只接受验证通过的产物**：任何校验失败、超时、异常都会触发 `restore_workdir_from_version`，本机工作区回滚，NAS 上的版本历史不会出现半成品。
3. **会话续接依赖固定路径**：`--resume <session_id>` 要求本机工作目录在多轮迭代之间保持同一物理路径，这是"本机 SSD 工作区"存在的根本原因。

---

## 5. 从零部署检查清单

严格按顺序，每一步都在本次环境搭建中实测过：

| 步骤 | 命令/操作 | 验证方式 |
|---|---|---|
| 1. Node 环境 | `nvm install 22 && nvm alias default 22` | `node --version` |
| 2. Claude Code CLI | `npm i -g --allow-scripts=@anthropic-ai/claude-code @anthropic-ai/claude-code` | `which claude && claude --version`，确认路径在 nvm 目录下，**不是**个人其他来源的 `claude` |
| 3. Python 环境 | `uv venv --python 3.12 backend/.venv && uv pip install --python backend/.venv/bin/python -r backend/requirements.txt` | `.venv/bin/python --version` |
| 4. PostgreSQL | 本机开发可直接用 `postgres` 超级用户连接，执行 `CREATE DATABASE <app_db>;` 即可。共享环境或生产环境须建专用账号（`CREATE ROLE` + `CREATE DATABASE ... OWNER`），**不要用超级用户账号跑应用** | `psql -U <app_user> -d <app_db> -c "select 1"` |
| 5. NAS 挂载 | 确认 CIFS/NFS 挂载点存在且可写 | `touch <mount>/.write_test && rm` |
| 6. LDAP | 从 IT 要到服务账号 bind DN/密码 + search base + filter | 真实域账号登录一次 |
| 7. `.env.dev` | 复制 `.env.dev.example`，按上面 4 项填入真实值 | 见下方"环境变量速查" |
| 8. 前端构建 | `cd frontend && npm ci && npm run build` | `frontend/dist/index.html` 存在 |
| 9. 启动 | 见根目录 README「方式二」 | `curl localhost:8000/api/health` 返回 `db_dialect: postgresql`、`ldap_mode: ldap` |

---

## 6. 环境变量速查（按"谁来提供"分类）

| 来源 | 变量 | 说明 |
|---|---|---|
| **IT / 域管理员** | `AUTH_LDAP_SERVER_URI`、`AUTH_LDAP_BIND_DN`、`AUTH_LDAP_BIND_PASSWORD`、`AUTH_LDAP_USER_SEARCH_BASE` | 企业 AD 服务账号，**密码不要进 git**（`.env*` 已在 `.gitignore`） |
| **平台/网关团队** | `LLM_GATEWAY_BASE_URL`、`LOCKED_MODEL_ID`（及可选 `DECONSTRUCT_MODEL_ID`、`DECONSTRUCT_API_KEY`） | 内网默认 LLM 网关地址与默认模型名（支持生成与拆图元分离配置） |
| **研发/运维可选** | `LOG_LEVEL` | 后端应用日志级别（默认 `INFO`） |
| **DBA / 自建** | `DATABASE_URL` | 生产应使用专用账号，非超级用户 |
| **存储管理员** | `STORAGE_NAS_DIR` | 真实 CIFS/NFS 挂载路径，注意是否与其他业务共用挂载点 |
| **自行生成（一次性）** | `JWT_SECRET`、`KEY_ENCRYPTION_SECRET` | 32 字节随机值；`KEY_ENCRYPTION_SECRET` 是 Fernet key，**开发与生产必须用不同的值**，否则两套环境的用户 BYOK Key 互相可解密 |
| **可选，留空即优雅降级** | `ASR_BASE_URL` | 留空时语音输入 API 返回 `ASR_UNAVAILABLE`，不影响其他功能 |
| **每个用户自己在前端设置** | （无对应环境变量） | BYOK API Key 通过 `/api/user/api-key` 提交，Fernet 加密存 `user_settings` 表，不进 `.env` |

---

## 7. 已知限制 / 后续待办

- **单引擎锁定（支持个人级多模型/多网关覆写）**：执行引擎固定为 `cc_cli`（`dsh_cli`/`dsh_gateway` 及旧 `ModelConfig` 表已移除），但已支持每位用户在个人设置中分别为原型生成与拆图元覆写模型名、API Key 与网关地址（见 `docs/11-Phase3-Harness与画布可视化编辑DesignSpec.md`）。
- **ASR 尚未对接真实服务**：代码已实现调用逻辑，但需要内网 ASR 团队提供真实 `ASR_BASE_URL`。
- **NAS 挂载权限隔离仅在应用层**：CIFS 挂载本身是 `0777`，依赖应用路径拼接做用户隔离；如需更强隔离需要和存储管理员协调挂载点的 ACL 策略。
- **单进程部署**（`--workers 1`）：SSE 事件总线和 `asyncio` 子进程管理都是进程内状态，水平扩展前需要先把 `RunEventBus` 换成跨进程方案（如 Redis Pub/Sub）。

---

## 8. 延伸阅读

- 启动命令与锁定架构声明：[`README.md`](../README.md)
- 数据模型字段字典与三环境配置分层：[`04-Phase1-DesignSpec.md`](./04-Phase1-DesignSpec.md)
- Phase 2 新增能力（设计稿拆图元与共享图元匹配）：[`07-Phase2-详细UserStory.md`](./07-Phase2-详细UserStory.md) ~ [`09-Phase2-DesignSpec.md`](./09-Phase2-DesignSpec.md)
- Phase 3 新增能力（可调 Harness、分模型配置、高保真重建与画布可视化编辑）：[`11-Phase3-Harness与画布可视化编辑DesignSpec.md`](./11-Phase3-Harness与画布可视化编辑DesignSpec.md)
