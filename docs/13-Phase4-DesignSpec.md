# 智能交互需求管理平台 — Phase 4 Design Specification（Project 1:N Page 独立孵化与自然语言联调架构）

> **版本与状态**：v2.0（2026-12-10 · 对齐冻结版 [12-Phase4-多屏高保真交互原型US与SFS.md](./12-Phase4-多屏高保真交互原型US与SFS.md) v2.0；已收口为 `Project (1) → Page (N) → Version (N)` 三层模型、彻底 REST 拆分、联调资产自动继承、步数预算放开与 Sketch 路线暂隐）  
> **参考基线**：[10-架构与部署Handoff.md](./10-架构与部署Handoff.md) / [11-Phase3-Harness与画布可视化编辑DesignSpec.md](./11-Phase3-Harness与画布可视化编辑DesignSpec.md)

---

## 一、核心架构决策：`Project → Page (screen | flow) → Version` 三层统一模型

Phase 4 v1.0 采用「单项目单版本线 + 设计稿池滚雪球叠加」模型，实际使用中发现单页高保真视觉调优与多屏跨页交互耦合在同一条版本线上，改乙页面容易误伤甲页面且版本回退互相牵连。

v2.0 在架构层引入 **`ProjectPage`（页面）** 作为项目与版本之间的一级实体，并将 **单页孵化（`screen`）** 与 **多屏联调原型（`flow`）** 统一建模在同一张 `project_pages` 表中：

```text
Project（项目：共享预置/拆图元素材库）
 ├── ProjectPage [page_type="screen"]  「甲-MiniPR」      ──▶ Page级参考PNG + 独立 Version V1..Vn + 独立 Chat/Session
 ├── ProjectPage [page_type="screen"]  「乙-PR手动全屏」  ──▶ Page级参考PNG + 独立 Version V1..Vn + 独立 Chat/Session
 ├── ProjectPage [page_type="screen"]  「丙-规则库」      ──▶ Page级参考PNG + 独立 Version V1..Vn + 独立 Chat/Session
 └── ProjectPage [page_type="flow"]    「联调原型」(唯一)  ──▶ 勾选已孵化 Page + 自然语言联调 ──▶ 独立 Version V1..Vn
```

### 1.1 `screen` 页与 `flow` 页对比矩阵

| 维度 | 单页孵化（`page_type = "screen"`） | 联调原型（`page_type = "flow"`，每项目唯一） |
| :--- | :--- | :--- |
| **核心职责** | 专注当前单张设计稿的 1:1 视觉还原与本页内微交互 | 将多个已孵化好的单 Page 放入同一上下文，用自然语言串联跳转与数据联动，并作为后续迭代主线 |
| **数量约束** | 每项目 `1..N` 个（新建项目默认自动创建 1 个 `页面 1`，至少保留 1 个） | 每项目固定 `1` 个（随项目自动创建或首次访问时初始化，不可删除） |
| **参考输入** | Page 级隔离的参考设计稿 PNG + 项目共享图元库 | 「已孵化 Page 选择器」（多选已有 `V1+` 的单 Page，默认最新版）+ 项目共享图元库 |
| **工作区结构** | 单页结构（`index.html / styles.css / data.js / app.js` 或单文件） | 模块化多屏目录：`index.html`（Shell）+ `styles.css` + `state.js` + `views/*.js` + `modals/*.js` + `app.js` |
| **NAS 版本快照** | `pages/<page_id>/versions/v{N}/index.html`（及可选 `src/`） | `pages/<page_id>/versions/v{N}/index.html` **+ `src/`（完整模块化源码树）** |
| **CC 步数预算** | 沿用单页合理预算 | **彻底放开写入步数限制**（保留防死循环兜底），优先保障多屏联调还原度与交互完整度 |
| **顶栏动作语义** | `导入 HTML` / `生成 SFS` / `导出 ZIP` 均作用于**当前单 Page** | `导入 HTML` / `生成 SFS` / `导出 ZIP` 均作用于**联调原型** |

### 1.2 范围收敛：Sketch 与「1秒直出 1:1」暂隐
- 因 Sketch 直出路线当前在复杂医疗界面上存在稳定性与排版偏差问题，本期**前端隐藏并禁用** Sketch 导入入口、Sketch 工具条、`1秒直出 1:1` 与 `写重建Prompt` 按钮（后端模块代码保留但不向前端开放调用，通过功能开关控制），集中全部精力打磨 **PNG 单页高保真孵化 → 多 Page 自然语言联调** 主链路。

---

## 二、数据模型、迁移与 NAS 存储隔离

### 2.1 新增 `ProjectPage` 表（`project_pages`）

| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `id` | `String(36)` PK | UUID |
| `project_id` | `String(36)` FK (`projects.id`, cascade delete) | 所属项目 ID |
| `name` | `String(120)` | 页面显示名称（单页如 `PR自动小屏`，联调页固定 `联调原型`） |
| `slug` | `String(64)` | ASCII/拼音安全标识（用于联调挂载目录 `.context/source_pages/<slug>/` 与 `.pf-page-<slug>` 样式前缀） |
| `page_type` | `String(16)` | `"screen"` 或 `"flow"`（同项目内 `page_type="flow"` 唯一） |
| `sort_order` | `Integer` | 左侧项目树展示排序（`screen` 页递增，`flow` 页固定排在底部） |
| `latest_version_number` | `Integer` | 当前页最新版本号（`0` 表示尚未生成版本） |
| `cc_session_id` | `String(128)` nullable | 该 Page 独立的 Claude Code 会话 ID |
| `created_at` / `updated_at` | `DateTime` | 创建与更新时间 |

### 2.2 既有表外键扩展与归属划分
- **下沉至 Page 级的表**（新增 `page_id: String(36)` FK → `project_pages.id`，cascade delete）：
  - `versions`：版本号 `version_number` 唯一约束改为 `(page_id, version_number)`。
  - `runs`：新增 `page_id` 与 `source_page_ids_json`（仅 `flow` 页记录本轮勾选组装的源单页 ID 及快照版本号）。
  - `chat_messages`：对话历史严格按 `page_id` 隔离。
  - `project_designs`：参考设计稿 PNG 下沉为 **Page 级隔离**（新增 `page_id`，切页时仅展示本页参考图）。
- **保持 Project 级共享的表**：
  - `shared_elements`（含预置 MRI SVG/PNG 素材与拆图元资产）继续归属 `project_id`，项目内所有 `screen` 与 `flow` 页共享可见。

### 2.3 老项目无损自动迁移策略
启动时执行幂等迁移（`database.py`）：
1. 对每个既有 `Project`：
   - 若无 `screen` 页，自动创建 1 条默认 `ProjectPage(name="页面 1", page_type="screen")`；
   - 若无 `flow` 页，自动创建 1 条唯一 `ProjectPage(name="联调原型", page_type="flow")`。
2. 将该 Project 下所有 `page_id IS NULL` 的 `versions`、`runs`、`chat_messages`、`project_designs` 批量回填为默认 `screen` 页的 `id`，并同步 `latest_version_number` 与 `cc_session_id`。
3. **NAS 路径双轨只读兼容**：
   - 新 Page 的工作区与版本目录统一落盘至：
     - `<NAS>/<user>/<project_id>/pages/<page_id>/workdir/`
     - `<NAS>/<user>/<project_id>/pages/<page_id>/versions/v{N}/index.html`（及 `src/`）
   - 读取历史版本时，若新路径不存在则自动回退读取旧路径 `<NAS>/<user>/<project_id>/versions/v{N}/`，**不搬动任何老文件，零数据损坏风险**。

### 2.4 删除单 Page 的保护与隔离规则
- 项目内仅剩最后 1 个 `screen` 页时禁止删除；`flow` 页禁止删除。
- 允许删除已被组装进 `flow` 页的单 Page（前端二次确认）；由于 `flow` 页每次运行都会把自身成果独立快照至 `pages/<flow_page_id>/versions/v{N}/`（含内联与继承资产），**删除单 Page 不会影响已生成的联调原型预览、迭代与离线导出**。

---

## 三、REST API 彻底拆分设计

采用 **纯粹的 REST 资源分层**：项目管理与 Page 列表挂在 `/api/projects/{project_id}` 下，所有 Page 级业务操作统一迁移至 `/api/pages/{page_id}/...`（老 `/api/projects/{project_id}/...` 路由在过渡期保留极薄内部转发至默认 `screen` 页并标记 `deprecated`，新前端与新单测全部对接 `/api/pages/{page_id}/...`）。

### 3.1 项目级接口（共享资源与 Page 管理）
- `GET /api/projects`：返回项目列表，每个项目附带精简的 `pages: list[PageSummary]`（含 `id, name, slug, page_type, latest_version_number, sort_order`），供左侧项目树一次渲染。
- `POST /api/projects`：新建项目时自动初始化 1 个默认 `screen` 页（`页面 1`）与 1 个 `flow` 页（`联调原型`）。
- `POST /api/projects/{project_id}/pages`：新建单 Page（`{ "name": "PR手动全屏" }`）。
- `PATCH /api/pages/{page_id}`：重命名 Page（`{ "name": "..." }`）。
- `DELETE /api/pages/{page_id}`：删除单 Page（校验非 `flow` 且非最后 1 个 `screen` 页）。
- 项目共享图元库接口保持 `/api/projects/{project_id}/elements...` 不变。

### 3.2 Page 级接口（统一服务 `screen` 与 `flow`）
- `GET /api/pages/{page_id}/versions` / `GET /api/pages/{page_id}/versions/{version_number}`
- `GET /api/pages/{page_id}/messages`
- `POST /api/pages/{page_id}/runs`
  - 请求体在现有字段基础上新增：`source_page_ids: list[str] = Field(default_factory=list)`（仅 `flow` 页生效，传入本轮勾选的源单 Page ID 列表，后端默认取各 Page 最新版本）。
- `GET /api/pages/{page_id}/designs` / `POST /api/pages/{page_id}/designs` / `PATCH /api/pages/{page_id}/designs/{design_id}` / `DELETE /api/pages/{page_id}/designs/{design_id}`（`screen` 页专属参考设计稿 CRUD）
- `POST /api/pages/{page_id}/visual-patch`（保留 `src/` + 增量写入 `visual_overrides.js`）
- `POST /api/pages/{page_id}/import-html`（导入 HTML 为当前 Page 的新版本）
- `POST /api/pages/{page_id}/sfs`（基于当前 Page 当前版本生成 SFS）
- `GET /api/pages/{page_id}/versions/{version_number}/export`（一键导出当前 Page 当前版本的离线包）

---

## 四、联调组装引擎与 Harness 契约（`flow` 页核心）

### 4.1 源单页挂载规则（`src/` 优先 + `index.html` 兜底）
当 `flow` 页发起 Run 且 `source_page_ids` 非空时，`prepare_flow_source_snapshot()` 将每个所选源单页的最新版本挂载到联调工作区的 `.context/source_pages/<slug>/`：
- **优先挂载 `src/`**：若源单页最新版本存在模块化 `versions/v{N}/src/` 目录，将其完整拷贝至 `.context/source_pages/<slug>/`（结构清晰、样式与逻辑天然分文件，避免单文件过长截断）；
- **单文件兜底**：若源单页仅存在打包后的单文件 `versions/v{N}/index.html`（内含全部 HTML + `<style>` + `<script>`），直接拷贝为 `.context/source_pages/<slug>/index.html`。
- 在 `.context/elements/manifest.json` 中写入 `source_pages` 清单（包含每个源页的 `page_id`、`name`、`slug`、`version_number`、`root_path`、`files: [...]`）。

### 4.2 跨页素材自动扫描与静默继承（防 404 核心机制）
在挂载 `source_pages` 的同时，后端自动执行一次资产依赖扫描：
1. 使用 `_ELEMENT_ASSET_RE`（匹配 `./assets/<sha256>.(png|svg)`）遍历所有被勾选源单页的 HTML/CSS/JS 文件，提取去重后的资产哈希集合；
2. 合并用户本轮在联调页手动勾选的额外图元素材；
3. 自动将全部依赖资产从项目/全局存储拷贝进联调工作区 `.context/elements/<hash>.<ext>` 并登记到 `manifest.json`；
4. 联调构建完成执行 `normalize_asset_paths()` 与离线导出 `build_offline_export_package()` 时，全部继承资产与新增资产一并打包，**用户无需在联调页手动重选甲、乙单页已用过的素材，彻底杜绝 404**。

### 4.3 联调 Prompt 契约与样式防冲突规范（`backend/app/runners/cc_cli.py`）
对齐既有「可编辑规则段 + 只读冻结契约段」分层，当目标页 `page_type == "flow"` 时追加运行时联调协议段：
- **模块化目录契约**：
  ```text
  workdir/
  ├── index.html          # 公共外壳（如顶部工作站栏）+ #view-root / #modal-root + 按序 <script src>
  ├── styles.css          # 全局 Design Tokens、外壳与通用弹窗遮罩样式 + 各页命名空间样式
  ├── state.js            # 共享 Mock Store + activeView / subPath / overlayStack + renderApp()
  ├── views/              # 每个源主视图独立 1 个模块（views/<slug>.js）
  ├── modals/             # 每个源弹窗/双窗独立 1 个模块（modals/<slug>.js）
  ├── visual_overrides.js # 可视化拖拽覆写补丁
  └── app.js              # 入口初始化与全局事件绑定
  ```
- **防样式冲突红线**：从 `.context/source_pages/<slug>/` 组装各单页时，禁止直接裸贴全局 `body` 或未隔离的 `.btn`/`.card` 样式覆盖其他页面；每个源单页的 DOM 根容器与专属样式必须包裹在唯一作用域前缀 `.pf-page-<slug>` 下，保留原单页 1:1 视觉保真度。
- **增量加页防退化**：当联调页已存在基线版本（`baseline_version >= 1`）且本轮挂载了新勾选的 `source_pages` 时，强制先 `Read` 联调当前的 `index.html` 与 `state.js`，仅将新源页封装为新的 `views/<slug>.js` 或 `modals/<slug>.js` 并接通交互，**严禁重写或破坏已有联调模块**。
- **步数预算彻底放开**：`flow` 页联调轮次不再受单页 `max_write_edit` 硬限制（仅保留极端防死循环上限与合理超时保护），以联调视觉与交互完整度为第一优先级。
- **源码级一致元素编号**：延续 `data-pf-component="<模块_语义名>"` 规范与 `SVG 仅引用 <img src="./assets/<hash>.svg">、禁抄 XML 源码` 红线。

---

## 五、前端交互设计（基于 `A · 浮岛画布`）

### 5.1 左侧「个人项目空间」二级树形层级（`ProjectSidebar` / `App.tsx`）
- 展开当前项目节点，清晰展示 `Project → Page` 层级：
  ```text
  ▾ 方案自动加载
      ├ 📄 PR自动小屏          V3
      ├ 📄 PR手动全屏          V2
      ├ 📄 规则库-文件夹层      V1
      ├ ＋ 新建页面
      └ 🔗 联调原型            V1（或「未组装」）
  ```
- 每个单 Page 节点支持悬浮重命名与删除（仅剩 1 个单页时禁用删除）；点击任意 Page 节点，画布、版本栏、对话流、参考区整体切换至该 Page 上下文。
- 左侧抽屉收起时，顶部项目选择器展示面包屑 `项目名 / 当前Page名 (Vn)`，随时明确当前所在层级。

### 5.2 右侧对话面板上下文区双态适配（`ChatTracePane.tsx`）
- **当处于单 Page（`screen`）时**：
  - 输入框上方展示 **本页参考设计稿区**（仅含当前 Page 上传的 PNG，多选勾选、放大预览、重命名、删除）；
  - 底部工具栏**隐藏/禁用 `Sketch` 与 `1秒直出` 相关按钮**，保留图元库、拆图元、视觉风格与发送。
- **当处于「联调原型」（`flow`）时**：
  - 输入框上方切换为 **「已孵化 Page 选择器」**：列出该项目内所有单 Page 卡片；
    - 已有 `V1+` 版本的 Page 支持点击多选勾选；每张卡片右侧展示**置灰禁用（`disabled`）的版本号下拉框**（默认显示当前最新版，如 `V3 · 最新`）；
    - 尚无版本的空 Page 置灰不可选，提示「先在单页生成 V1」；
    - 勾选超过 3 个 Page 时展示轻量软提示（*“单轮建议先勾选 2~3 个核心页起盘，其余页面可后续增量追加”*，不拦截提交）。
  - 底部工具栏仅保留图元库与发送（无 Sketch 入口）。

### 5.3 既有高复用组件保持一致
- `PreviewCanvas.tsx`：`演示模式 | 编辑模式` 分段开关、`导出 ZIP`、`visual-patch` 原样复用，自动绑定当前 `activePageId`。
- `ElementLibraryModal.tsx`：项目级共享图元库（含 `.svg` 与透明 `.png` 棋盘格预览与 `.SVG` 徽标）保持项目级共享不变。

---

## 六、分阶段实施计划（v2.0 增量落地）

由于预置 MRI SVG/PNG 素材、多图挂载基础设施、`src/` 快照机制、`演示模式 | 编辑模式` 分段开关和图元库棋盘格均已在现网 `feat/phase4-m3` 就绪，v2.0 只需拆分为 **2 个干净的里程碑**：

| 里程碑 | 核心交付范围 | 涉及核心文件 | 验证方式 |
| :--- | :--- | :--- | :--- |
| **M1：Page 底座、REST 拆分与联调组装引擎** | `ProjectPage` 模型与老项目自动迁移 + `versions/runs/messages/designs` 下沉 `page_id` + NAS `pages/<page_id>/` 双轨兼容路径 + `/api/pages/{page_id}/...` 完整 REST 路由 + `flow` 源单页挂载（`src/` 优先）与跨页素材自动继承扫描 + `flow` 联调 Prompt 契约与步数放开 | `models.py`, `database.py`, `schemas.py`, `storage.py`, `validator.py`, `run_manager.py`, `runners/base.py`, `runners/cc_cli.py`, `main.py`, `tests/*` | 新增 `pytest` 覆盖老项目迁移、Page CRUD 与删除隔离、REST `/api/pages/{id}/...` 全链路、跨页素材自动继承与离线导出、联调 Prompt 装配 |
| **M2：前端树形 Page 管理、联调选页器与 Sketch 暂隐** | `types.ts` / `api.ts` 切换至 `/api/pages/{page_id}/...` + 左侧「个人项目空间」二级树（新建/重命名/删除/切换 + 联调入口）+ 顶栏面包屑 + `ChatTracePane` 单页参考图隔离 / 联调「已孵化 Page 选择器（含禁用版本下拉与 >3 软提示）」+ 隐藏禁用 Sketch 入口 | `types.ts`, `api.ts`, `App.tsx`, `TopBar.tsx`, `ProjectSidebar`（或对应左侧栏组件）, `ChatTracePane.tsx` | `npm run build` 零 TypeScript 报错 + 按 `docs/12` 第四节 7 步 E2E 清单实测跑通 |
