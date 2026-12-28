# ProtoForge · AI 交互原型工作台（智能交互需求管理平台）

> 基于 **FastAPI + React 19 + TypeScript 5.7 + 统一单 Codex CLI Slim Harness（个人 BYOK）+ 自部署 Langfuse v3 可观测评测** 的企业级内网交互原型生成、多屏联调、Agentic 设计稿拆图元、共享设计稿库与 HTML 工作台平台。

---

## 核心能力与架构概览

- **模块化后端分层（Python 3.12 + FastAPI）**：`backend/app/main.py` 仅做应用组装；144 条 HTTP 路由按域拆分于 `backend/app/routers/`，领域服务沉淀于 `backend/app/services/`（`version_write_service.py`、`design_library_service.py`），轻量直调统一收口至 `backend/app/llm_gateway.py`。
- **统一单 Codex Slim Harness（`backend/app/harness/`）**：所有 Agentic 长任务（原型生成、多轮 Visual RSI 视觉自迭代、SFS/选区交互文档、设计稿 Agentic 拆图元）全部收口至 **`@openai/codex`（已锁定 `0.180.0`）** + `CodexAdapter`（白名单环境变量隔离、`workspace-write` 沙箱、页面级/临时 `CODEX_HOME` 隔离、`turn.completed` 显式终态校验）；员工可在个人设置中为「原型生成」与「拆图元」配置网关、模型与 Fernet 加密托管 API Key。
- **异步 Agentic 拆图元与零连接占用 SSE**：设计稿拆图元支持 Codex CLI 工具裁切 + `view_image` 自检，通过 `DeconstructJob` 异步作业表与 `deconstruct_manager.py` 提供 `POST /jobs`、`GET /jobs/{id}/stream?afterSeq=N`、`POST /jobs/{id}/cancel` 实时流式进度与真正进程终止（同时保留 `/extract` 同步兼容）；所有 SSE 端点鉴权后立即释放 DB 连接（0 空闲连接）。
- **自部署 Langfuse v3 可观测与离线评测**：内置有限队列 + 脱敏 + 严格 fail-open 的 `app/harness/telemetry.py`（默认关闭，开启后零阻塞上报 Trace / Generation / Score），配套独立 6 服务栈 [`deploy/docker-compose.langfuse.yml`](./deploy/docker-compose.langfuse.yml) 与 11 类 Golden Dataset 离线评测脚本 `backend/scripts/run_langfuse_eval.py`。
- **多页原型与安全版本一致性**：支持项目内多屏单页（`screen`）与多屏联调页（`flow`）、页面级版本软删除（保留历史单调版本号）、不可变物理快照目录（`v{num}_{uuid}`）与项目级读写锁（`ProjectRWLock`）+ 页面写锁保护。
- **唯一依赖源 & 唯一环境变量源**：
  - Python 依赖以 `backend/pyproject.toml` + `backend/uv.lock` 为唯一事实源，`backend/requirements.txt` 仅由 `uv export` 自动导出。
  - 环境变量统一置于**仓库根目录**（禁止使用 `backend/.env`，支持 `ENV_FILE=.env.dev` / `.env.prod`）：[`.env.example`](./.env.example)、[`.env.dev.example`](./.env.dev.example)、[`.env.prod.example`](./.env.prod.example)。
- **企业 AD 认证与空间隔离**：支持 AD LDAP 两步 `Search + Bind`（本地调试支持 `AUTH_LDAP_ENABLED=false` Mock 模式），`HttpOnly` JWT Cookie 鉴权，个人工作目录与 SSD `/data/work/{uid}/{pid}`、页面级/临时 `CODEX_HOME` 物理隔离。
- **共享图元库、设计稿库、MasterGo 与 HTML Studio**：图元按 SHA-256 落盘 NAS 共享池，支持手动点选或自动匹配直出、团队设计稿库增量分支融入、MasterGo MCP 直连导入、HTML 工作台状态图与 SFS 文档草稿，以及断网离线包 `{project}_V{n}_offline.zip` 导出。
- **内网 ASR（可选）**：`ASR_BASE_URL` 留空时语音输入接口返回 `ASR_UNAVAILABLE`；配置后走 OpenAI 兼容 `/v1/audio/transcriptions`。

---

## 标准启动方式（仓库不保留 `start.*` 启动脚本）

### 方式一：生产 / 容器化一键编排（Docker Compose）

```bash
cp .env.prod.example .env.prod
# 在 .env.prod 中填入真实 AD LDAP、KEY_ENCRYPTION_SECRET、JWT_SECRET、内网网关与 ASR 地址
docker compose --env-file .env.prod -f deploy/docker-compose.prod.yml up -d --build

# （可选）按需独立拉起自部署 Langfuse v3 可观测栈（与业务栈解耦）
cp deploy/.env.langfuse.example deploy/.env.langfuse
docker compose --env-file deploy/.env.langfuse -f deploy/docker-compose.langfuse.yml up -d
```

> 本地 Docker 联调可复制 `.env.example` 为根目录 `.env`，执行 `docker compose up -d --build`；纯断网 Linux 服务器推荐打包离线镜像导入启动，详见 [设计规格说明书 1.4 节](./docs/04-Phase1-DesignSpec.md)。

### 方式二：Linux 裸机验收 / 本地开发（`uv` + `nvm` + `uvicorn`）

后端虚拟环境统一通过 `uv sync --locked --python 3.12` 安装（确保与 `backend/uv.lock` 严格一致）。PNG 单页视觉重建需准备 Chromium（可用 `CHROMIUM_EXECUTABLE_PATH` 指定已安装浏览器，或运行 `uv run python -m playwright install chromium`）。

```bash
# 1. 构建前端静态产物（供 FastAPI 统一托管）
cd frontend && npm ci && npm run build && cd ..

# 2. 同步后端隔离虚拟环境（Python 3.12）
cd backend && uv sync --locked --python 3.12 && cd ..

# 3. 准备根目录 .env.dev（切勿放进 backend/.env）
cp .env.dev.example .env.dev

# 4. 确认 nvm 全局安装的 codex CLI 在 PATH 最前方，再启动 FastAPI（必须 --workers 1）
export PATH="$(dirname "$(nvm which 22)")":$PATH
which codex && codex --version
cd backend
ENV_FILE=.env.dev uv run --locked uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload --workers 1
```

---

## 本地一键质量门禁与离线评测

```bash
# 运行完整后端 + 前端门禁（uv lock/export、Ruff、路由契约、pytest、TS、ESLint、前端单测与构建）
./scripts/check.sh --all

# 按需单跑后端或前端
./scripts/check.sh --backend
./scripts/check.sh --frontend

# 运行 11 类 Golden Dataset 离线确定性评测（零 LLM 调用，可选 --push-langfuse）
cd backend && PYTHONPATH=. uv run --locked python scripts/run_langfuse_eval.py --mode offline
```

---

## 常见坑排查

- **`codex` 命令解析到错误版本或找不到**：启动前务必执行 `export PATH="$(dirname "$(nvm which 22)")":$PATH` 并用 `which codex && codex --version` 确认优先命中 nvm Node 22 的 `@openai/codex`（容器镜像锁定 `0.180.0`）。
- **改了 `.env.dev` 后接口没生效**：后端进程不会热重载 `.env.dev`，需重启 uvicorn 进程。
- **必须保持单 Worker（`--workers 1`）**：内存级项目/页面互斥锁、SSE 事件总线与子进程句柄依赖单进程模型。
- **新增 `docs/*.md` 文档未出现在 `git status`**：`.gitignore` 默认忽略 `docs/*`，需显式添加 `!docs/<filename>.md`。

---

## 默认演示账号（Mock LDAP 模式）

> 仅当 `AUTH_LDAP_ENABLED=false` 时生效，生产开启企业 AD LDAP 后自动禁用（定义见 `backend/app/config.py`）。

| 域账号（`username`） | 密码（`password`） | 显示名称 |
| :--- | :--- | :--- |
| `zhangsan` | `123456` | 张三 (产品经理) |
| `lisi` | `123456` | 李四 (交互设计师) |
| `wangwu` | `123456` | 王五 (前端架构师) |
| `admin` | `admin123` | 系统管理员 |

---

## 工程与规格文档索引

### 架构、规范与 Agentic Coding 入口
| 文档 | 说明 |
| :--- | :--- |
| [AGENTS.md](./AGENTS.md) | **AI Agent 与开发者必读手册**：目录速查、锁序/快照/会话铁律、一键门禁与暗坑清单 |
| [docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md) | 架构地图、路由分层、并发契约与本地门禁 |
| [docs/CODING_STANDARDS.md](./docs/CODING_STANDARDS.md) | 后端 Google Python Style 与前端 Google TypeScript / React 19 编码规范 |
| [docs/MODERNIZATION_PLAN.md](./docs/MODERNIZATION_PLAN.md) | 现代化重构（M1~M3）与稳定性加固（S1~S6）全历程记录 |
| [docs/CODEX_HARNESS_PROPOSAL.md](./docs/CODEX_HARNESS_PROPOSAL.md) | 统一单 Codex Slim Harness + Langfuse v3 + Agentic 拆图元 RFC |
| [docs/CODEX_HARNESS_MILESTONES.md](./docs/CODEX_HARNESS_MILESTONES.md) | C1.1–C4.1 分阶段实施规格、风险门禁与验收标准 |

### 产品需求与设计规格文档
| 文档 | 说明 |
| :--- | :--- |
| [01-Phase1-云文档审阅版.md](./docs/01-Phase1-云文档审阅版.md) | 业务主流程图、数据隔离边界、User Stories 与 WBS |
| [04-Phase1-DesignSpec.md](./docs/04-Phase1-DesignSpec.md) | 三环境矩阵、配置分层、核心表设计与 API 契约 |
| [09-Phase2-DesignSpec.md](./docs/09-Phase2-DesignSpec.md) | Phase 2 设计稿拆图元与共享图元自动匹配设计规格 |
| [10-架构与部署Handoff.md](./docs/10-架构与部署Handoff.md) | 部署架构图、从零部署检查清单与环境变量速查 |
| [11-Phase3-Harness与画布可视化编辑DesignSpec.md](./docs/11-Phase3-Harness与画布可视化编辑DesignSpec.md) | Phase 3 Harness、高保真重建与画布可视化编辑规格 |
| [13-Phase4-DesignSpec.md](./docs/13-Phase4-DesignSpec.md) | Phase 4 多屏高保真交互原型与联调页设计规格 |
| [ProtoForge-Milestone规划.md](./docs/ProtoForge-Milestone规划.md) | v0.1 ~ v1.0 演进规划与内网迁移解耦红线 |
