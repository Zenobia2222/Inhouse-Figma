# ProtoForge · AI 交互原型工作台（智能交互需求管理平台）

> 基于 **FastAPI + React 18 + Claude Code CLI（唯一锁定 Claude Sonnet + 个人 BYOK）** 的企业级内网交互原型生成与团队共享图元工作台。

---

## 核心能力与锁定架构

- **锁定单引擎 + 个人可调 Harness / 分模型配置**：后端与容器镜像统一集成 **`cc_cli`（`@anthropic-ai/claude-code`）**，默认模型由 `LOCKED_MODEL_ID=claude-sonnet-4-6` 决定，同时支持员工在个人设置中分别为「原型生成」与「拆图元」覆写模型、网关、API Key 及生成侧 Harness 参数（工具仍严格限定在无 Bash/Web 的安全白名单内），保持 **6 张核心表**。
- **唯一环境变量配置源**：配置统一置于**仓库根目录**（禁止使用 `backend/.env`，支持通过 `ENV_FILE=.env.dev` / `.env.prod` 区分环境），所有环境模板已做完全脱敏：
  - 通用模板：[`.env.example`](./.env.example)
  - 开发/Linux 裸机验收模板：[`.env.dev.example`](./.env.dev.example)
  - 生产 Docker Compose 模板：[`.env.prod.example`](./.env.prod.example)
- **企业 AD 认证与空间隔离**：支持 AD LDAP 两步 `Search + Bind`（本地调试支持 `AUTH_LDAP_ENABLED=false` Mock 模式），`HttpOnly` JWT Cookie 鉴权，个人项目数据与 SSD `/data/work/{uid}/{pid}`、`/data/cc_home/{uid}` 物理隔离。
- **Agent 工具白名单**：`AGENT_ALLOWED_TOOLS`（默认 `Read,Write,Edit,Glob,Grep`）控制 `cc_cli` 可调用的工具集合，由 `run_manager.py` 在每次调用时读取；无 Bash/Web，禁止越权执行或联网。
- **内网 ASR（可选）**：`ASR_BASE_URL` 留空时语音输入接口返回 `ASR_UNAVAILABLE` 并提示改用文字输入，不影响其余功能；配置后走 OpenAI 兼容 `/v1/audio/transcriptions`。
- **个人 BYOK 加密托管**：员工自助配置个人 API Key（Fernet 对称加密存 `user_settings`，全程掩码脱敏零明文回显）。
- **共享图元库与单段自动直用**：图元按 SHA-256 落盘 NAS 共享池，支持手动点选或单段自动匹配直出、对话留痕及一键剔除重跑。
- **双维风格与离线导出**：4 套前端外壳 × 5 套语义配色 + 3 套只读 CC Plugin（`clinical-dark` / `industrial-light` / `standard-balanced`）；导出统一输出 `{project}_V{n}_offline.zip`（含断网 CSP 与 `assets/`）。

---

## 标准启动方式（仓库不保留 `start.*` 启动脚本）

### 方式一：生产 / 容器化一键编排（Docker Compose）

```bash
cp .env.prod.example .env.prod
# 在 .env.prod 中填入真实 AD LDAP、KEY_ENCRYPTION_SECRET、JWT_SECRET、内网网关与 ASR 地址
docker compose --env-file .env.prod -f deploy/docker-compose.prod.yml up -d --build
```

> 本地 Docker 联调可复制 `.env.example` 为根目录 `.env`，执行 `docker compose up -d --build`；纯断网 Linux 服务器推荐打包离线镜像导入启动，详见 [设计规格说明书 1.4 节](./docs/04-Phase1-DesignSpec.md)。

### 方式二：Linux 裸机验收 / 本地开发（`uv` + `nvm` + `uvicorn`）

PNG 单页重建需要在后端虚拟环境安装 `backend/requirements.txt` 中的依赖，并准备 Chromium（可用 `CHROMIUM_EXECUTABLE_PATH` 指定已安装的浏览器）。没有系统浏览器时，可在该虚拟环境运行 `python -m playwright install chromium`。

默认自动路由下，单张设计稿首次生成或重构 V1 使用 Claude Code，按 1920×1200 等比居中，视觉评审使用拆图元模型配置。在「模型与 API Key → 原型生成 Harness」中设置单步输出（默认 100000，最高 128000 tokens，受模型和网关限制）、硬超时（默认 1800 秒，最高 3600 秒）、精修轮数（默认 2，0 关闭，1 仅质检，最多 4）和目标保真度（默认 85%）。目标分数用于提前停止，不保证每次达到；渲染或评审不可用时请查看运行记录。MasterGo 快照、联调页面和已有版本的普通修改不进入 PNG 精修流程。

```bash
# 1. 构建前端静态产物（供 FastAPI 统一托管）
cd frontend && npm ci && npm run build && cd ..

# 2. 准备根目录 .env.dev（切勿放进 backend/.env）
cp .env.dev.example .env.dev

# 3. 确认 nvm 全局安装的 claude CLI 在 PATH 最前方，再启动 FastAPI
export PATH="$(dirname "$(nvm which 22)")":$PATH
cd backend
ENV_FILE=.env.dev uv run uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload --workers 1
```

---

## 常见坑排查

- **`claude` 命令解析到错误版本**：若本机已用其他方式（如个人工作用的 Claude Code CLI）安装过 `claude`，`PATH` 顺序不对会导致后端 `cc_cli` runner 调到错误的二进制（`shutil.which("claude")` 按 `PATH` 顺序取第一个匹配）。启动前务必执行 `export PATH="$(dirname "$(nvm which 22)")":$PATH`，确保 nvm 安装的那份排在最前，并用 `which claude` 确认路径。
- **改了 `.env.dev` 后接口没生效**：后端进程不会自动重新读取环境变量文件，需重启进程（`--reload` 只监听 Python 代码变化，不含 `.env.dev`）。
- **`ModelConfig` / `/api/config/model` 已不存在**：锁定架构下模型完全由 `LOCKED_MODEL_ID` + `LLM_GATEWAY_BASE_URL` 决定，无需、也无法通过数据库或管理接口切换模型。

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

## 文档索引

| 文档 | 说明 |
| :--- | :--- |
| [01-Phase1-云文档审阅版.md](./docs/01-Phase1-云文档审阅版.md) | 业务主流程图、数据隔离边界、11 条精简 User Stories 与 WBS |
| [02-Phase1-详细UserStory.md](./docs/02-Phase1-详细UserStory.md) | 独立审查版目标范围、详细 User Stories 与功能点拆解 |
| [03-Phase1-SFS软件功能规格说明书.md](./docs/03-Phase1-SFS软件功能规格说明书.md) | 平台基础能力（`PF-001 ~ PF-005`）追溯矩阵、交互规格与业务不变量 |
| [04-Phase1-DesignSpec.md](./docs/04-Phase1-DesignSpec.md) | 三环境矩阵、L1/L2/L3 配置分层、6 表 ER 图与完整字段字典、CLI 固化参数与 API 契约（`v1.0`） |
| [05-Phase1-验收标准与测试清单.md](./docs/05-Phase1-验收标准与测试清单.md) | Phase 1 准出门禁、`AC-01 ~ AC-23` 验收用例与 10 分钟演示脚本 |
| [06-Phase1-Milestones与开发排期.md](./docs/06-Phase1-Milestones与开发排期.md) | M0 ~ M4 里程碑任务拆解与 Exit Gate |
| [07-Phase2-详细UserStory.md](./docs/07-Phase2-详细UserStory.md) | Phase 2.0/2.1 设计稿拆图元与共享图元自动匹配 User Story |
| [08-Phase2-SFS软件功能规格说明书.md](./docs/08-Phase2-SFS软件功能规格说明书.md) | Phase 2.0/2.1 设计稿拆图元功能规格说明书 |
| [09-Phase2-DesignSpec.md](./docs/09-Phase2-DesignSpec.md) | Phase 2.0/2.1 设计稿拆图元架构与接口设计规格 |
| [10-架构与部署Handoff.md](./docs/10-架构与部署Handoff.md) | 部署架构图、代码模块图、核心生成流程图、从零部署检查清单与环境变量速查，面向接手同事 |
| [11-Phase3-Harness与画布可视化编辑DesignSpec.md](./docs/11-Phase3-Harness与画布可视化编辑DesignSpec.md) | Phase 3 个人多模型/网关、可调生成 Harness、高保真 HTML 重建与画布可视化编辑设计规格 |
| [ProtoForge-Milestone规划.md](./docs/ProtoForge-Milestone规划.md) | v0.1 ~ v1.0 演进规划、已锁定架构决策与内网迁移解耦红线 |
