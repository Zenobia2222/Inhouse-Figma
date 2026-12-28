# 架构地图

> AI 编程代理与新成员快速上手入口见根目录 [`AGENTS.md`](../AGENTS.md)，编码规范见 [`CODING_STANDARDS.md`](./CODING_STANDARDS.md)。

## 1. 目录职责

| 目录 / 文件 | 职责 |
| --- | --- |
| `AGENTS.md`, `CLAUDE.md` | Agentic Coding 权威操作手册（铁律、门禁、暗坑） |
| `scripts/check.sh` | 本地与 CI 一键质量门禁（`--all` / `--backend` / `--frontend`；后端运行 303 项核心稳定性、Harness、拆图元与评测回归集） |
| `backend/app/main.py` | FastAPI 应用组装、lifespan、中间件、router 挂载与 SPA catch-all |
| `backend/app/routers/` | 按业务域拆分的 HTTP 路由（12 个域模块 + `deps.py` + `serializers.py`） |
| `backend/app/services/` | 领域服务层（`version_write_service.py`、`design_library_service.py`） |
| `backend/app/harness/` | 单 Codex Slim Harness 底座（`codex_adapter.py`、`profiles.py`、`settings.py`、fail-open Langfuse v3 `telemetry.py`） |
| `backend/app/llm_gateway.py` | 共享轻量直调 LLM 网关（Visual Critic、模型探测、提交说明、交互文档、图层审校） |
| `backend/app/run_manager.py`, `sfs_manager.py`, `deconstruct_manager.py` | 单 worker 异步任务编排（原型/RSI、SFS、拆图元异步作业）、并发槽位、SSE 事件总线与崩溃恢复 |
| `backend/app/deconstruct.py`, `deconstruct_codex.py` | 确定性拆图元后处理管线（`source_pixels` 契约）与 Codex 工具裁切/自检执行器 |
| `backend/app/layers/`, `matching/`, `rendering/`, `interaction/` | 视觉重建、静态几何分析（`static_geometry.py`）、图层对齐与校准流水线 |
| `backend/tests/` | pytest 回归测试集（`conftest.py` 统一隔离运行时目录与 DB）与 `fixtures/`（Codex JSONL + 11 类离线评测集） |
| `backend/scripts/` | `check_route_contract.py`（144 条有序路由与 OpenAPI 契约检查）与 `run_langfuse_eval.py`（离线评测 + Langfuse Score） |
| `frontend/src/` | React 19 + TS 5.7 入口（`App.tsx`、`api.ts`、`types.ts`、`hooks/`、`utils/`、`components/`） |
| `plugins/`, `.claude/skills/`, `deploy/` | 只读风格插件、SFS 反向工程技能脚本、生产 Docker/Nginx 与独立 `docker-compose.langfuse.yml` |

## 2. 请求路径与模块归属

- 系统、认证、设置、元素：`app/routers/system.py`、`auth.py`、`settings.py`、`elements.py`。
- 项目、页面、设计稿、版本：`app/routers/projects.py`、`pages.py`、`designs.py`、`versions.py`（项目与页面版本接口分别保留各自状态码与行为；版本支持软删除 `is_deleted` 且保留单调历史版本号）。
- 任务与事件流：`app/routers/runs.py`、`sfs.py`；MasterGo 与解构：`mastergo.py`、`deconstruct.py`（包含 4 个异步 `deconstruct/jobs` SSE/取消端点并保留同步 `/extract` 兼容；全仓共 144 条 HTTP 路由，0 重复）。
- 鉴权/资源归属依赖位于 `app/routers/deps.py`，ORM 响应转换位于 `app/routers/serializers.py`。
- `app/design_library_routes.py` 与 `app/html_routes.py` 保留原位（`html_routes` 双挂载于项目与页面路径，共享 `_ANALYSIS_JOBS`；`design_library_routes` 必须保持 `{image_hash}.png` 先于 `{asset_id}`）。

## 3. 核心并发、存储与前端契约（硬约定）

1. **单向依赖与封装**：`routers → services / managers → models / storage`；下层禁止反向导入 `routers` 或 `main`；禁止跨模块导入 `_private` 符号。
2. **统一锁顺序**：单页写/删/启动与基线切换一律按 `project_rw_lock(project_id).shared()` → `page_version_write_lock(page_id)` 获取；仅 `delete_project` 获取 `project_rw_lock(project_id).exclusive()`；获取锁后必须刷新 ORM 并复检运行态与对象存活。
3. **版本写入与不可变快照**：所有版本正文写入（普通导入、HTML Studio、visual-patch、AI 生成、redesign）统一经 `version_write()` 预占 DB 版本号再发布至唯一物理快照目录 `v{num}_{uuid}`（redesign 为 `v1_r{uuid}`），读取一律以 `ProjectVersion.nas_path` 与 `get_nas_version_root()` 为准。
4. **软删除与主屏镜像**：用户可见查询一律过滤 `is_deleted == False`，版本号分配 `MAX(version_num)` 包含全历史行；仅默认主屏页同步镜像 `Project` 版本/基线/回滚字段。
5. **单 Codex Harness、Langfuse 遥测与 SSE**：所有 Agentic 长任务通过 `app/harness/codex_adapter.py` 执行（白名单 `env`、`workspace-write` 沙箱、隔离 `CODEX_HOME`、`turn.completed` 终态校验），轻量直调统一走 `app/llm_gateway.py`；`app/harness/telemetry.py` 有限队列 + 脱敏 + 严格 fail-open（默认关闭，永不阻断业务）；所有 SSE 端点（`runs`、`sfs-runs`、`deconstruct/jobs`）鉴权后立即释放 DB session（流式期间 0 活跃 DB 连接）且由 `deploy/nginx.conf` 关闭缓冲；生产部署保持 `--workers 1`；SPA 兜底路由必须最后注册。
6. **前端会话与单调合并**：页级异步回调一律走 `pageSession` + `createRequestCounter()` 守卫；页面态回写一律走 `mergeProjectPageUpdate()`（避免整棵 `res.project` 覆盖兄弟页或 V4 覆盖 V5）；拆图元异步任务走 `createDeconstructJobController` 6 重守卫（含 `localEditVersion` 防止迟到结果覆盖手工画框）。
7. **唯一依赖源**：`backend/pyproject.toml` + `backend/uv.lock` 为唯一事实源，`backend/requirements.txt` 仅由 `uv export` 生成。

## 4. 本地一键门禁

```bash
# 运行后端（核心稳定与回归测试集）+ 前端完整门禁
./scripts/check.sh --all

# 修改路由前先保存基线，修改后传入 ROUTE_CONTRACT_BASELINE 严格比对
PYTHONPATH=backend backend/.venv/bin/python backend/scripts/check_route_contract.py --dump /tmp/route-baseline.json
ROUTE_CONTRACT_BASELINE=/tmp/route-baseline.json ./scripts/check.sh --backend
```

## 5. 已知架构边界与长期演进路线（Overhaul Roadmap）

以下 5 项属于当前架构的已知结构边界，**不建议在常规业务迭代中用局部补丁勉强对抗**；仅在业务规模命中触发条件时单独立项重构：

| 架构边界 | 当前现实 | 长期 Overhaul 方案 | 建议触发条件 |
| --- | --- | --- | --- |
| **前端手动异步状态编排** | `App.tsx` 与弹窗手工维护 `pageSession` / request counter / `mergeProjectPageUpdate` 多套防乱序守卫 | 引入 TanStack Query + Zustand，按 `['page', pageId, ...]` 托管服务端状态、取消与失效 | **最高 ROI 演进项**：前端并行开发或新异步交互明显增多时优先立项 |
| **`Project` 主屏双写冗余列** | `projects` 表冗余存储主屏页 `current_version` / `baseline_version` / `session_id` / `pending_revert_note` | Schema 迁移移除 4 个冗余列，由序列化层从主屏 `ProjectPage` 动态拼装，保持 API 兼容 | 下一次涉及数据库结构迁移时顺手治理 |
| **共享可变 `workdir` 目录** | Run、Baseline、Import、Visual Patch、删除版本共享页面常驻工作目录，依赖复杂锁矩阵防踩踏 | Per-Run 隔离临时工作目录（从不可变快照克隆，提交新快照后销毁），解耦 CLI `--resume` 对固定 cwd 的绑定 | 需要同页多分支并发生成或重写 Runner 会话模型时 |
| **单进程内存锁与单 Worker** | `ProjectRWLock`、页面写锁、并发槽位、SSE 事件总线与子进程句柄全在单进程内存，强依赖 `--workers 1` | 独立任务队列（Redis + ARQ/Celery 或 PG `SKIP LOCKED`）+ Redis Pub/Sub SSE + 独立 Worker | 团队并发增长导致单实例吞吐成为真实瓶颈时 |
| **SQLite 测试 vs PG 生产差异** | 自动化测试全部运行在 SQLite WAL（`FOR UPDATE` 为空操作），无法验证 PostgreSQL 真实行锁与死锁 | CI 增加 PostgreSQL 容器跑并发稳定性回归套件，并引入 Alembic 替代启动期手写列迁移 | 生产稳定运行于 PostgreSQL 且出现并发锁排查需求时 |
