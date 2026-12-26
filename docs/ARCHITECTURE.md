# 架构地图

## 从哪里开始

| 目录 | 职责 |
| --- | --- |
| `backend/app` | FastAPI 应用入口 `main.py`、按域拆分的 `routers/`、`services/`、业务编排、生成与校验、数据库和文件存储 |
| `backend/tests` | pytest 接口回归、业务场景和算法测试（由 `conftest.py` 统一隔离） |
| `backend/scripts` | 路由契约检查等维护脚本 |
| `frontend/src` | React 入口 `main.tsx`、工作台 `App.tsx`、领域 `hooks/`、组件、API 客户端和类型 |
| `plugins` | 按风格组织的设计插件与资源 |
| `deploy` | 生产环境 Docker Compose 和 Nginx 配置 |

## 请求路径与新增路由

`app/main.py` 仅负责应用组装、lifespan、中间件、router 挂载与 SPA fallback；所有业务接口已按域拆分至 `app/routers/`，共享领域服务沉淀至 `app/services/`。`schemas.py` 定义请求与响应，`run_manager.py` 和 `sfs_manager.py` 编排任务，`runners/` 执行生成，`layers/`、`matching/`、`rendering/` 处理图层、匹配与渲染。`database.py` 和 `models.py` 管理数据库访问与映射，`storage.py` 管理文件路径和存储。

新增接口应直接放入对应 `app/routers/` 模块：

- 系统、认证、设置、元素分别归入 `system.py`、`auth.py`、`settings.py`、`elements.py`。
- 项目、页面、设计稿、版本归入 `projects.py`、`pages.py`、`designs.py`、`versions.py`。项目与页面版本接口分别保留各自的状态码和行为。
- 任务与事件流归入 `runs.py`、`sfs.py`，MasterGo 导入和设计稿解构归入 `mastergo.py`、`deconstruct.py`。
- 鉴权、资源归属和依赖注入放在 `deps.py`，ORM 到响应模型的转换放在 `serializers.py`。
- `app/design_library_routes.py` 与 `app/html_routes.py` 当前保留原位。HTML 路由同时挂载在项目和页面下。

## 硬约定

依赖单向流动，从路由到业务服务，再到数据与存储。下层禁止反向导入路由或应用入口。
禁止跨模块导入 `_private` 名称，共享能力应提供公开接口。SPA 兜底路由必须最后注册，避免遮蔽 API 和静态资源。
后端依赖以 `backend/pyproject.toml` 和 `backend/uv.lock` 为唯一事实源，`requirements.txt` 仅由 uv 导出。

## 本地门禁

在仓库根目录用 Bash 执行。改路由前运行一次保存基线，改后复用同一路径，仅执行 compare，避免覆盖基线。

```bash
set -eo pipefail
cd backend
uv lock --check
uv sync --locked --python 3.12
uv export --locked --no-dev --no-emit-project --format requirements-txt --no-header | diff -u requirements.txt -
uv run --locked ruff check app tests scripts
uv run --locked pytest tests/test_asset_preview_guard.py tests/test_mvp_suite.py tests/test_html_routes.py -q -ra
contract=${CONTRACT:-/tmp/requirement-platform-routes.json}
if [ ! -f "$contract" ]; then
  PYTHONPATH=. uv run --locked python scripts/check_route_contract.py --dump "$contract"
fi
PYTHONPATH=. uv run --locked python scripts/check_route_contract.py --compare "$contract"
cd ../frontend
npm ci
npm run typecheck
npm run lint
npm test
npm run build
```
