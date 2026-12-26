# RequirementPlatform 代码现代化改造规划（Milestone & 双引擎协作规范）

> **定位**：聚焦**代码结构、工程护栏、可读性与可维护性**（不涉及业务 Feature 变更），专为**高速迭代期 + 人机双引擎（Gemini Neon × Codex GPT-6.3 Astra）协同开发**设计。  
> **状态**：已通过 Gemini Neon × GPT-6.3 Astra 联合代码核查与 Grill 对齐。

---

## 1. 改造目标与核心原则

### 为什么现在做
当前仓库约 **50,352 行**业务源码（后端 Python 30,134 行 + 前端 TS/TSX/CSS 20,218 行），在高速迭代中积累了明显的“可读性与并行摩擦”问题：

| 维度 | 当前基线事实 | 对高速迭代的直接影响 |
|---|---|---|
| 巨石入口 | `backend/app/main.py` 3,325 行（83 条路由，含 1 组重复注册）；`frontend/src/App.tsx` 2,128 行（56 个 `useState`） | 多分支并行必撞车；人与 AI 均需加载过长上下文才能定位修改点 |
| 超长函数 | 后端 `>= 100` 行函数 42 个；`run_manager.py` 含 1,171 行和 722 行巨型函数 | 逻辑分支难以局部推理，极易改一处牵十处 |
| 耦合与私有越界 | 5 组双向循环依赖、130 处函数内延迟 import、43 处跨模块 import `_private` 符号；`run_manager.py` 反向依赖 `design_library_routes.py` | 内部重构极易引发隐性回归 |
| 测试与护栏缺失 | 后端有 382 个 pytest 收集项但存在模块级 import 污染风险；无 `pyproject.toml`/`uv.lock`/`ruff`/ESLint/CI；`package.ps1` ZIP 交付链漏打包 `plugins/` 与 `deploy/` | 低级错误无法秒级拦截，不同环境/worktree 复现成本高 |
| 积极资产 | 前端 `strict: true` 且 `any` / `@ts-ignore` 均为 **0**；测试对 `app.main` 仅 4 处显式 monkeypatch | 具备低风险渐进重构的安全网 |

### 四条改造铁律
1. **绝不封版大重写**：每个 Milestone 拆成可当天/次日合入的小批次，随时可停，不阻塞业务 Feature 分支。
2. **结构 PR 与 Feature PR 严格分离**：结构搬迁坚持 **Zero Behavior Change**，出问题可一秒 `git revert`。
3. **先立护栏，再拆巨石**：先让新增代码自动受检，再用行为基线兜底拆包，避免一边拆旧一边增新债。
4. **以“可验证契约”替代机械行数指标**：不设 `main.py <= 200 行` 这类表面 KPI，以**路由归属清晰、无重复注册、完整 OpenAPI + 运行时路由清单零回归、测试稳定可复现**为准绳。

---

## 2. 整体 Milestone 路线图

| Milestone | 主题 | 优先级 / 时机 | 核心产出 | 风险等级 |
|---|---|---|---|---|
| **M1** | 工程护栏、行为基线与交付链修复 | **Phase 1（立即执行）** | pytest 隔离、`pyproject.toml` + `uv.lock` + 自动导出 `requirements.txt`、`ruff`、ESLint + `npm test`、`package.ps1` 修复、`docs/ARCHITECTURE.md` | 极低 |
| **M2** | `main.py` 路由分层拆包与去重 | **Phase 1（紧随 M1）** | `finalize-kinds` 重复路由去重；按域拆出 `backend/app/routers/`；完整 OpenAPI + 运行时路由零回归 | 低 |
| **M3** | 解除反向依赖与核心巨石拆解 | **Phase 2（业务间隙推进）** | 抽离 `design_library` 服务层解除 `run_manager -> routes`；`run_manager.py` 阶段拆解；`App.tsx` 状态与 hooks 拆解 | 中 |
| **M4** | 数据库迁移体系与前后端契约同步 | **Phase 3（随 PG/API 演进）** | `db_base.py` 解耦 + Alembic 迁移基线评估；FastAPI OpenAPI → TypeScript 自动类型生成 | 中 |
| **M5** | 算法子包 Facade 化与死代码清理 | **Phase 4（视觉基线就绪后）** | 为 `layers/`、`matching/`、`rendering/`、`interaction/` 建对外 Facade，清理未引用模块 | 中高 |

> **当前锁定执行范围：M1 + M2**。M3~M5 仅作路线对齐，不提前动工。

---

## 3. M1 & M2 详细任务拆分

### M1：工程护栏、行为基线与交付链修复

#### M1.1 测试环境隔离与行为基线（先建安全网）
- **范围**：
  - 新增 `backend/tests/conftest.py`（或统一入口钩子），在 `app.config` / `app.database` 导入前统一初始化隔离的测试数据库与临时存储路径，消除 `test_mvp_suite.py`、`test_html_routes.py`、`test_asset_preview_guard.py` 之间的收集顺序依赖。
  - 新增只读基线脚本（如 `backend/scripts/check_route_contract.py`），可导出并比对：
    1. 完整 `app.openapi()`（paths、methods、components、operationId、状态码、tags）；
    2. FastAPI 运行时路由清单（检测重复 `method + path` 与注册顺序）。
  - 在 `frontend/package.json` 接入已有 `frontend/tests/png-flow.test.mjs` 作为 `npm test`（并明确声明其构建依赖）。
- **明确不动**：不改任何业务代码与 API 行为。

#### M1.2 Python 依赖锁定与交付链修复
- **范围**：
  - 记录当前 `backend/.venv` 已验证通过的依赖版本，避免首次 lock 意外大版本升级。
  - 新增 `backend/pyproject.toml`（区分生产依赖与 `dev` 依赖组：`pytest`、`pytest-asyncio`、`ruff`）并生成 `backend/uv.lock`。
  - 确立 **`pyproject.toml` + `uv.lock` 为唯一事实源**，`backend/requirements.txt` 通过 `uv export --locked --no-dev --no-emit-project --format requirements-txt --no-header` 自动生成，保持与现有 `Dockerfile` 100% 兼容，禁止手工双维护。
  - 修复 `package.ps1`：补齐 `plugins/`、`deploy/` 与新工程配置文件，避免跳过过期 `frontend/dist` 构建。

#### M1.3 静态护栏、杂物清理与架构地图
- **范围**：
  - **后端 Ruff**：在 `backend/pyproject.toml` 配置 `ruff`，第一阶段阻断高信噪比规则（`E4`, `E7`, `E9`, `F`），为 FastAPI `Depends(...)` 豁免 `B008`；**暂不阻断 `E501`（行宽）**，不做全仓 `ruff --fix`，避免污染 `git blame`。`I`/`B` 规则先统计基线再分批收敛。
  - **前端 ESLint Flat Config**：接入 `eslint` + `typescript-eslint` + `eslint-plugin-react-hooks`（`rules-of-hooks: error`，`exhaustive-deps: warn`）；`package.json` 补 `typecheck`、`lint`、`test` 脚本；仅做 `tsc --noEmit --noUnusedLocals --noUnusedParameters` 存量评估，不盲目一刀切阻断。
  - **仓库清理**：`git rm --cached backend/.uvicorn-8848.log`；更新 `.gitignore` 增加 `.venv/`、`.ruff_cache/` 与 `!docs/ARCHITECTURE.md`、`!docs/MODERNIZATION_PLAN.md`。
  - **架构地图**：新增 1 页纸 `docs/ARCHITECTURE.md`，明确目录分层、新增路由归属规则与禁止跨模块 import `_private` 约定。

---

### M2：`main.py` 路由分层拆包与契约零回归

#### M2.0 重复路由去重（独立小提交）
- **范围**：
  - 为 `POST /api/projects/{project_id}/deconstruct/finalize-kinds` 补回归测试。
  - 删除 `backend/app/main.py` 中重复注册的第二份定义（保留首次注册实现，消除 136 → 135 的已知重复项）。

#### M2.1 共享依赖/序列化层 + 外围路由拆包
- **范围**：
  - 抽离 `backend/app/routers/deps.py`（仅负责鉴权、资源归属校验与通用依赖注入）与 `backend/app/routers/serializers.py`（ORM → Schema 序列化辅助）。
  - 拆出低耦合外围路由：
    - `routers/system.py`（`/api/health`, `/api/config`, `/api/profiles`, `/api/ops`, `/api/asr`）
    - `routers/auth.py`（`/api/auth/*`, `/api/user/*`）
    - `routers/settings.py`（`/api/settings/*` 及兼容别名）
    - `routers/elements.py`（`/api/elements/*`）

#### M2.2 核心项目与页面路由拆包
- **范围**：
  - 拆出：
    - `routers/projects.py`（项目 CRUD 与默认页保障 `_ensure_project_pages` 原样搬迁）
    - `routers/pages.py`（`/api/pages/*` 页面管理与编辑）
    - `routers/designs.py`（项目设计图管理）
    - `routers/versions.py`（项目级与页面级版本、基线、预览、HTML 导入——**保持项目与页面接口各自独立实现，不顺手合并**，尊重已有状态码差异）

#### M2.3 运行态与集成路由拆包 + 入口收口
- **范围**：
  - 拆出：
    - `routers/runs.py`（`/api/runs/*`、run 启动与 SSE 流）
    - `routers/sfs.py`（`/api/sfs-runs/*`、`/api/sfs-skills/*` 及 SSE）
    - `routers/mastergo.py`（MasterGo 导入与 bundle）
    - `routers/deconstruct.py`（设计稿解构）
  - 公开化 `main.py` 原先跨模块 import 的稳定常量/配置（如 prompt 常量与 skill 路径，不触碰 `run_manager.py` 内部）。
  - 同步更新 2 处测试 monkeypatch 目标路径：
    - `backend/tests/test_phase4_v2_pages.py`（`organize_requirements`）
    - `backend/tests/test_design_library.py`（`extract_components_via_vision`）
  - **严格保留的红线**：
    - `design_library_routes.py` 与 `html_routes.py` 保持原位与原挂载方式不动（含 `html_routes` 双挂载共享 `_ANALYSIS_JOBS` 与 `design_library_routes` 的 `{image_hash}.png` 优先于 `{asset_id}`）。
    - SPA catch-all `/{full_path:path}` 保留在 `main.py` 最后注册（兼容 `test_asset_preview_guard.py` 对 `_dist_dir` 的 patch）。
    - 保持 `lifespan`、孤儿任务恢复、CORS、请求追踪顺序以及单 worker 约束不变。

---

## 4. Gemini (Neon) × Codex (GPT-6.3 Astra) 协作方式

### 4.1 角色分工矩阵

| 职责 | Gemini (Neon · 主协调者) | Codex (GPT-6.3 Astra · 执行与审查专家) |
|---|---|---|
| 需求对齐、Milestone 规划与用户沟通 | **主责** | 参与方案 Grill / 挑刺 |
| 边界清晰的代码改造、测试编写与工具链落地 | 仅处理极小配置/文档修正 | **主责**（按子任务在独立 worktree 执行） |
| 架构与风险双审（Grill / Second Opinion） | 全局视角 + 最终拍板 | 源码级深度核查 + 隐患挖掘 |
| Diff 审查、质量门禁复核与 Git 集成 | **主责**（统一 `commit` 与 `--ff-only` 合入） | **禁止**执行任何 Git 写操作 |

### 4.2 标准协作工作流

```mermaid
flowchart LR
    A["Gemini 定义子任务 Spec & 验收命令"] --> B["delegate_task 派发 Astra (worktree)"]
    B --> C["Astra 在独立 worktree + 独立 .venv 实现并自测"]
    C --> D["Astra 保留未提交现场并汇报变更 + 实测日志"]
    D --> E["Gemini 审查 Diff & 独立复跑门禁命令"]
    E -->|通过| F["Gemini 统一 commit 并 --ff-only 合入 main"]
    E -->|需返工| G["开新子线程附精确缺陷与补丁基线"]
    G --> C
```

### 4.3 委派硬性契约（每次 `delegate_task` 必带）
1. **隔离执行**：显式 `isolation: "worktree"`、`providerInstanceId: "codex"`、`model: "gpt-6.3-astra"`；默认串行委派，禁止子线程二次委派或新建 worktree。
2. **推理档位**：常规清晰搬迁/配置用 `reasoningEffort: "low"`；复杂审查、基线排障、高风险拆包用 `reasoningEffort: "medium"`；禁止更高档位。
3. **独立 Python 环境**：每个 worktree 必须使用独立的 `.venv`，严禁共享主仓或其他 worktree 的虚拟环境（Windows 下额外设置 `UV_CACHE_DIR` 与 `UV_LINK_MODE=copy`）。
4. **Git 写保护**：Astra 严禁执行 `git add / commit / merge / rebase / push / reset`，仅保留干净的未提交改动现场并汇报修改/新增文件清单及命令实测输出。
5. **自包含任务包**：每次派发必须写清「目标范围、禁止修改的文件、硬性红线、可直接复制执行的验收命令」。
6. **返工规则**：发现问题不原地拉扯，基于已提交基线或精确差异开新子线程定向修复。

---

## 5. 分级验收标准（Acceptance Gates）

### 5.1 通用门禁（M1 落地后，所有 PR 必过）
```bash
# 后端依赖一致性 + 静态检查 + 全量测试
cd backend
uv lock --check
uv export --locked --no-dev --no-emit-project \
  --format requirements-txt --no-header | diff -u requirements.txt -
uv run --locked ruff check app tests scripts
uv run --locked pytest -q -ra

# 前端类型检查 + Lint + 单测 + 构建
cd frontend
npm run typecheck
npm run lint
npm test
npm run build
```

### 5.2 M1 专项验收标准
- [ ] **测试隔离达标**：单文件运行 `test_mvp_suite.py`、`test_html_routes.py`、`test_asset_preview_guard.py` 与全量 `pytest -q -ra` 结果一致，明确记录并核对已知条件 `skip` 项。
- [ ] **依赖与构建可复现**：`uv sync --locked --python 3.12` 与 `uv export | diff -u requirements.txt -` 均无异常；仓库根目录 `docker build -t requirement-platform:m1 .` 通过（或记录环境受限项）；`package.ps1` 打包内容包含 `plugins/`、`deploy/` 与工程配置。
- [ ] **护栏零误伤**：`ruff check` 通过且无全仓格式化噪声；前端 `npm run lint`（`rules-of-hooks` error、`exhaustive-deps` warn）通过；已记录 `tsc --noUnusedLocals --noUnusedParameters` 存量评估结果。
- [ ] **仓库清洁**：`git ls-files 'backend/*.log'` 为空；`git check-ignore -v docs/ARCHITECTURE.md docs/MODERNIZATION_PLAN.md` 均不被忽略。

### 5.3 M2 专项验收标准（零行为回归）
- [ ] **契约零差异**：拆分前后使用同一锁版本运行 `check_route_contract.py`：
  - 完整 `app.openapi()`（paths、components、operationId、状态码、tags）零意外差异；
  - 运行时路由清单仅减少 1 条已知重复路由（`POST .../deconstruct/finalize-kinds`），其余顺序与数量完全一致。
- [ ] **关键运行态全验证**：
  - SPA catch-all、静态资源 MIME、未知 `/api/*` 404、越权请求 401/403、设置路由别名；
  - `html_routes` 项目/页面双挂载及共享 `_ANALYSIS_JOBS`；
  - 普通 runs 与 SFS 两条 SSE 流的 `afterSeq`、响应头、断线重连与取消；
  - `lifespan` 启停、数据库初始化、各 manager 单例一致。
- [ ] **AI 可读性验收（体感验收）**：任意抽取 3 个典型后端接口需求（如“修改页面版本接口”“新增元素库筛选参数”“调整 MasterGo 导入校验”），AI 均能在 **1 次目录定位**内直接打开对应 `<= 400` 行的单一 router 文件，无需再翻阅数千行 `main.py`。
