# RequirementPlatform 代码现代化改造规划（Milestone & 双引擎协作规范）

> **定位**：聚焦**代码结构、工程护栏、可读性与可维护性**（不涉及业务 Feature 变更），专为**高速迭代期 + 人机双引擎（Gemini Neon × Codex GPT-6.3 Astra）协同开发**设计。  
> **状态**：M1–M3（结构现代化）、S1–S5（稳定性与数据安全加固）已完成并通过 XHigh 终审；S6（规范、文档与 PR 9413 对齐）经独立外审（`e278197`）确认 0 P0、检出 5 项并发与前端边界 P1，已形成 S7 收口建议与长期架构演进边界（见第 7 节）。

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

| Milestone | 主题 | 状态 / 优先级 | 核心产出 | 风险等级 |
|---|---|---|---|---|
| **M1** | 工程护栏、行为基线与交付链修复 | ✅ 已完成（`942f7a7..348ee26`） | pytest 隔离、`pyproject.toml` + `uv.lock` + 自动导出 `requirements.txt`、`ruff`、ESLint + `npm test`、`package.ps1` 修复、`docs/ARCHITECTURE.md` | 极低 |
| **M2** | `main.py` 路由分层拆包与去重 | ✅ 已完成（`3b0bfd7..f8ed57a`） | `finalize-kinds` 重复路由去重；按域拆出 `backend/app/routers/`；`main.py` 3,325 → 228 行；完整 OpenAPI + 运行时路由零回归 | 低 |
| **M3** | 解除反向依赖与核心巨石拆解 | ✅ 已完成（`0cd5863..3ccd79e`） | `design_library_service` 解除 `run_manager -> routes`；`run_manager.py` 阶段拆解（722→123 / 1171→145）；`App.tsx` hooks/modals 抽离（`useState` 56→27） | 中 |
| **S1** | 外审收口 + 轻量化 P1 修复 | ✅ 已完成（`e9904bf..ef88548`） | 修复测试预算冲突（P1-5）、补齐交付缺件（P1-7）、收敛 `routers/` 私有导入（P2-1）、修复 SSE 长连接占池（P1-3）、修复 `finalize-kinds` 并发竞态（P1-4） | 低 |
| **S2** | Run 生命周期补偿与项目/页面状态统一 | ✅ 已完成（`9602ad1..d327311`） | 修复项目删除无视非首页运行 & 多页同号版本 500（P1-2）；修复 `active_run_id=None`、取消/refresh 漏锁与 `commit_version` 后假失败（P1-1） | 中 |
| **S3** | 并发版本写入一致性与前端切页防护 | ✅ 已完成（`534d338..04b68d5`） | 攻克并发版本写入导致 DB/NAS 内容错配（P0-1，含 `html_routes.py`）；统一前端 `pageSession` 防止切页异步串台（P1-6） | 中 |
| **S4** | 提交取消安全、锁边界与容器路径收口 | ✅ 已完成（`573312f..80a3a29`） | 强引用独立提交任务与取消核验（P0-A）、`redesign` 不可变快照目录切换（P0-B）、提交临界区/项目互斥/容器 SFS 路径/剩余前端守卫 | 中 |
| **S5** | 唯一快照目录、读写锁边界与前端单调合并 | ✅ 已完成（`9cc86b6..aac861f`） | 全版本唯一物理目录 `v{num}_{uuid}`、显式快照根、锁定 `set_baseline`、写者优先 `ProjectRWLock`、Run/SFS 重启恢复、前端按页单调合并（XHigh 终审 `PASS`） | 中 |
| **S6** | 规范、文档、Agentic Coding 与 PR 9413 对齐 | ✅ 已提交（`168784c..e278197`） | 落地 `AGENTS.md` / `CLAUDE.md` / `.editorconfig` / `scripts/check.sh` / `CODING_STANDARDS.md`；Google Python & TS/React 规范收紧；补齐主要软删除读取入口（外审检出 5 项 P1 转入 S7） | 低 |
| **S7** | 二轮外审 5 项 P1 闭环与门禁诚实化 | 🟡 待拍板执行 | 闭环 Run 锁内刷新、主屏 SQL 显式镜像、SFS 提交恢复、前端删除时序与末版 loading、门禁脚本严格化与永久回归测试 | 低 |
| **M4** | 数据库迁移体系、CI 与前后端契约同步 | 后续演进 | 补齐自动化 CI、Alembic 迁移基线 + PG 并发测试、清理剩余 3 项历史 Phase 4 测试契约、视需求接入 OpenAPI → TS 类型生成 | 中 |
| **M5** | 深度结构演进与算法子包治理 | 后续演进（按触发条件） | 前端 TanStack Query + Zustand 化、移除 `Project` 双写镜像列、Per-Run 隔离工作目录、超长前端组件拆分、视觉基线就绪后治理算法子包 | 中高 |

> **阶段原则**：S7 仅做小而美的精准止血与门禁诚实化（不触碰 M5 大架构重写），复审 `PASS` 后即停止持续重构、全面回归正常业务迭代。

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

---

## 6. 独立外审结论与稳定性专项规划（S1 / S2 / S3）

> 基于对 `051c1aa..3ccd79e`（10 个 commit）的独立并发故障注入审查，外审结论为：**保留全部 10 个 commit、无需回滚、可以 push；暂缓继续大规模拆巨石，立即转向稳定性与可信门禁专项。**

### 6.1 外审分级问题处置总表

| 编号 | 级别 | 归属 | 问题描述 | 排期 |
|---|---|---|---|---|
| **P0-1** | P0 | 存量架构风险 | 并发版本写入先写 NAS 再插 DB，失败请求会静默覆盖成功版本正文 | **S3** |
| **P1-1** | P1 | 存量架构风险 | RunManager 生命周期缺补偿：`active_run_id=None`、早取消/refresh 失败永久占锁、`commit_version` 成功后通知报错误标 `failed` | **S2** |
| **P1-2** | P1 | 存量架构风险 | 项目级与页面级状态分裂：非首页运行时仍可 `DELETE` 项目；多页同号 V1 时项目级预览/导出 500 | **S2** |
| **P1-3** | P1 | 存量架构风险 | SSE 长连接使用 `Depends(get_db)` 持续占用数据库连接池，高并发订阅会打满 PG 连接池 | **S1** |
| **P1-4** | P1 | 存量逻辑 | `finalize-kinds` 首次写入存在先读后写竞态，并发请求互相覆盖且均返回成功 | **S1** |
| **P1-5** | P1 | M1 引入/固化 | `conftest.py` 写死 `RUN_TIMEOUT_SECONDS=60` 导致 `test_v0_visual_rsi.py` 稳定失败；`test_mvp_suite.py` 删除共享运行目录 | **S1** |
| **P1-6** | P1 | 存量前端风险 | 前端切页期间任务提交/上传回调无统一页面会话保护，过期响应可能清空新页草稿并抢占 SSE | **S3** |
| **P1-7** | P1 | M1.2 遗漏 | `package.ps1` / `Dockerfile` 缺少 `.claude/skills/reverse-sfs-*`、`backend/mastergo-adapter`、`frontend/eslint.config.js` | **S1** |
| **P2-1** | P2 | M2 副作用 | 跨模块导入私有符号从 43 反弹至 79（新 `routers/` 占 40） | **S1** |
| **P2-2~2-5** | P2 | 中长期债 | RunManager 按状态所有权再拆分、DesignLibraryService 事务收拢、前端 hooks/reducer 收敛、自动化 CI 与存量 3 项契约漂移测试确认 | **M4 / M5** |

### 6.2 S1 ~ S3 详细拆分与验收标准

#### S1：外审收口 + 轻量化 P1 修复
- **S1.1 测试预算与隔离修正（P1-5）**：
  - 移除 `backend/tests/conftest.py` 中写死的 `RUN_TIMEOUT_SECONDS="60"`（恢复默认预算，使 `test_v0_visual_rsi.py` 全绿），仅在超时专项测试中局部 `monkeypatch` 预算；修正 `test_mvp_suite.py` 清理逻辑避免删除其他模块的共享运行根目录。
- **S1.2 交付链补件与路由公开接口收敛（P1-7 + P2-1）**：
  - `package.ps1` 与 `Dockerfile` 补齐 `.claude/skills/reverse-sfs-*`、`backend/mastergo-adapter`、`frontend/eslint.config.js`（并验证缺件不再导致 SFS 测试失败）。
  - 将 `routers/deps.py`、`routers/serializers.py`、`routers/projects.py` 中跨模块复用的稳定接口改为公开命名（去 `_` 前缀），`deconstruct.py` 改走 `design_library_service.read_design_upload`，将跨模块私有导入数降至重构前以下。
- **S1.3 SSE 连接池释放与 `finalize-kinds` 原子更新（P1-3 + P1-4）**：
  - `routers/runs.py` 与 `routers/sfs.py` 的 SSE 路由改为鉴权完成后立即关闭 DB session，不在 `EventSourceResponse` 生命周期内持续持有数据库连接；补连接池占用回归测试（空闲 SSE 期间连接池占用 = 0）。
  - `routers/deconstruct.py` 的 `finalize-kinds` 改为数据库条件更新 `UPDATE elements SET element_kind = :kind WHERE id = :id AND element_kind IS NULL AND is_deleted = FALSE`，依据 `rowcount` 判定首次成功；补并发首次写入回归测试。

#### S2：项目/页面状态统一与 RunManager 生命周期补偿
- **S2.1 项目级与页面级状态统一（P1-2）**：
  - `DELETE /api/projects/{project_id}` 必须检查该项目下**全部页面**的 `is_running`（及活动 run），任一页面运行中均拒绝删除（409）。
  - 项目级版本预览/导出/查询接口统一先解析目标页面（默认主屏页），消除多页同号 V1 导致的 `MultipleResultsFound` 500 错误；补多页并发删除与多页 V1 预览/导出回归测试。
- **S2.2 RunManager 生命周期补偿（P1-1）**：
  - 创建 `Run` 时显式预先生成 `id`（避免 `claim_page()` 在 `db.add` 前读到 `None` 导致 `active_run_id=None`）。
  - 统一启动后失败/早取消/refresh 异常的补偿释放，保证任何异常路径下 `Run.status`、`is_running`、`active_run_id`、`_active_slots`、`_tasks` 与 `_seq_locks` 全部幂等归零。
  - 确立 `commit_version()` 为不可逆成功分界点：版本落库提交成功后，后续 `announce_version()` 等通知异常不得推翻 `final_status = "success"` 或触发工作区回滚。
  - 将外审故障注入场景（`earlycancel`、`refresh`、`announce`）固化为永久 pytest 回归测试。

#### S3：并发版本写入一致性（P0-1）与前端切页防护（P1-6）
- **S3.1 版本并发写入与 NAS 一致性（P0-1）**：
  - 所有版本写入入口（页面 HTML 导入、项目 HTML 导入、视觉补丁、Run 版本提交等）统一走页面级写入互斥协议。
  - 先获得版本写入资格，使用独立临时目录暂存产物，数据库提交策略与文件发布顺序满足：**竞争失败或提交失败的请求绝不能覆盖已提交版本的 NAS 正文**。
  - 将外审的并发双请求交错实验固化为永久回归测试，验证失败后已提交 V1 文件正文保持请求 A 的内容。
- **S3.2 前端切页异步会话防护（P1-6）**：
  - 统一页面会话标识（page session token），纳入任务提交、重试、临时图上传（含 `finally` 计数递减）与 SSE 订阅回调，防止切页后过期响应清空新页草稿或劫持当前 SSE 连接。

---

## 7. 二轮独立外审（`e278197`）根因分级与 S7 收口建议

> 基于 Astra 对 `f664cc3..e278197` 的严格只读独立外审（含 9 项后端并发/故障注入探针 + 前端真实回调乱序复现）：**0 P0、5 P1、9 P2，路由契约 140 条跨提交零差异**。为避免无限打补丁，按「可局部根治 / 可精准止血（架构债）/ 必须立项 Overhaul」三桶划分处置边界：

### 7.1 桶 1：局部修补即可彻底根治（建议全部纳入 S7）
- **P1-5（`168784c` 新增回归）**：`App.tsx` 末版删除分支改为复用 `loadVersionPreview(targetPageId, null)`，消除旧预览请求取消后 `loadingPreview` 永久卡死。
- **P1-3（SFS 孤儿任务）**：`sfs_manager.py` 预生成 `run_id`，将 `await db.commit()` 纳入启动失败恢复 `try` 块，提交结果不确定时通过独立短会话核验落库态再收敛终态（对齐 `RunManager` 协议）。
- **轻量高收益 P2（按需随手带走）**：
  - **P2-1**：删除高版本导致 `current_version == baseline_version` 时同步清理过时 `pending_revert_note`（需确认产品语义）。
  - **P2-4**：`update_*_commit_message` 加页面写锁或原子 `WHERE is_deleted IS FALSE`，禁止写入已软删除版本。
  - **P2-5**：`create_project_page` / `rename_page` 获取 `project_rw_lock(project_id).shared()`，消除与 `delete_project` 竞争导致的 `StaleDataError`。
  - **P2-9**：`AppModalsHost.tsx` 为 `HtmlStudioHost` 增加 `key={activePage.id}` 防止跨页复用内部上传状态。
- **工程门禁与文档诚实化**：`scripts/check.sh` 显式指定不存在的 `ROUTE_CONTRACT_BASELINE` 时直接失败退出（禁止静默自比较）；核心包 Ruff 补上 `D100`；移除脚本内全局 `RUN_TIMEOUT_SECONDS=60` 注入；文档明确区分 148 项核心回归集与 467 项全量测试。

### 7.2 桶 2：当下可精准止血、长期属架构债（建议 S7 止血并补永久回归测试）
- **P1-1（Run 锁内刷新）**：`run_manager.py` 拿到 `project_rw_lock.shared()` + `page_version_write_lock` 后，以 `populate_existing=True` 刷新 `target_page`，重新确定隐式基线与 `pending_revert_note`，杜绝过期基线与已删版本提示注入大模型。
- **P1-2（主屏镜像 SQL 显式更新）**：`_sync_project_version()` 改为在锁内显式刷新 `Project` 或执行 SQL `UPDATE projects SET ...`，彻底规避 SQLAlchemy 过期 ORM 脏追踪漏写 `pending_revert_note = None`。
- **P1-4（前端删除响应时序保护）**：`App.tsx` `handleDeleteVersion` 调整守卫顺序并引入页级写时序保护，防止迟到删除响应将更新后的 V5 running 覆盖回退，同时避免旧闭包 `selectedVersion` 误切当前预览。
- **P2-6（前后端 redesign 口径一致）**：由后端在页面序列化中提供或前后端统一“仅历史从未生成 V2+ 且 V1 存活时允许重构”的判定（避免前端可见按钮点击报 409）。

### 7.3 桶 3：不纳入 S7，记入长期 Overhaul 路线图
详见 [`ARCHITECTURE.md` 第 5 节](./ARCHITECTURE.md#5-已知架构边界与长期演进路线overhaul-roadmap)：前端 TanStack Query + Zustand 化、数据库移除 `Project` 主屏冗余列、Per-Run 隔离临时工作目录、多 Worker 队列与 SSE 外置、PostgreSQL CI 并发测试与 Alembic 迁移体系。
