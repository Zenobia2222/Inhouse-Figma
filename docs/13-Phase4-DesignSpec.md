# 智能交互需求管理平台 — Phase 4 Design Specification（一页/多页双轨生成与多屏交互原型）

> **版本与状态**：v1.2（2026-12-10 · 同步 `main` 提交 `5370dd4`：M1 后端底座已合入 `7c04341`，对齐 `0722e2f` 生成侧 Prompt「可编辑规则段 + 只读冻结契约段」分层；基于已冻结的 [12-Phase4-多屏高保真交互原型US与SFS.md](./12-Phase4-多屏高保真交互原型US与SFS.md)）  
> **参考基线**：[10-架构与部署Handoff.md](./10-架构与部署Handoff.md) / [11-Phase3-Harness与画布可视化编辑DesignSpec.md](./11-Phase3-Harness与画布可视化编辑DesignSpec.md)

---

## 一、核心架构决策：一页生成 vs 多页生成双轨模型

Phase 3 的单页高保真重建链路已经在现网验证稳定；如果强行让简单单页项目也套用多屏路由与弹窗栈骨架，会引入多余样板代码和回归风险。反之，如果把 8 张 MRI 界面稿硬塞进 Phase 3 的单文件迭代模型，随着代码膨胀到 1,500+ 行，多轮迭代必然发生跨屏误改。

因此，Phase 4 在架构层面明确区分 **一页生成（Single-Page Mode）** 与 **多页生成（Multi-Screen Mode）**，并支持在**零额外表单负担**的前提下从单页平滑升级为多页。

### 1.1 双轨对比矩阵

| 维度 | 一页生成（Single-Page Mode，沿用 Phase 3） | 多页生成（Multi-Screen Mode，Phase 4 新增） |
| :--- | :--- | :--- |
| **典型场景** | 单张设计稿 1:1 高保真重建与单屏交互微调 | 多张设计稿（如 8 张 MRI 界面稿）串联同级视图、父子钻取、弹窗叠加/双窗并排 |
| **自动判定条件** | 项目设计稿数 `<= 1` 且本轮未附带新设计稿，且工作区无 `views/` 或 `modals/` 目录 | 满足任一即启用：① 项目设计稿池 `>= 2` 张；② 本轮勾选多张设计稿；③ 已有版本上附加了新设计稿；④ 工作区已存在 `views/` 或 `modals/` 目录 |
| **工作区文件结构** | 现有 4 文件（`index.html / styles.css / data.js / app.js`）或单文件 | **模块化多屏目录**：`index.html`（Shell）+ `styles.css` + `state.js` + `views/*.js` + `modals/*.js` + `app.js` |
| **NAS 版本快照** | `versions/v{N}/index.html`（打包后的单文件 HTML） | `versions/v{N}/index.html`（打包后的预览/导出单文件）**+ `versions/v{N}/src/`（完整模块化源码树）** |
| **迭代与回退恢复** | `sync_baseline_to_workdir()` 仅同步 `index.html`（清理旧 CSS/JS） | 若 `versions/v{N}/src/` 存在，优先将 `src/` 完整恢复到 `workdir`，**保持物理模块隔离与无损回退** |
| **预览与离线导出** | `bundle_local_workspace_html()` 打包 → 预览 / 离线 `.zip` | 复用同一套 `bundle_local_workspace_html()`（原生支持子目录 `<script src="views/...">` 自动内联）→ 预览 / 离线 `.zip` |

### 1.2 单页 → 多页的平滑升级与可视化拖拽兼容
- **平滑升级**：当用户用第 1 张主屏 PNG 生成 `V1` 后，若后续在项目设计稿池补充第 2~8 张 PNG，并在画布点选按钮附加新设计稿发起 `V2`，系统自动切换至 **多页生成契约**，引导 Agent 保留 `V1` 的主界面视觉与顶栏作为外壳与初始主视图，抽离共享 `state.js`，并将新设计稿作为独立的 `views/<slug>.js` 或 `modals/<slug>.js` 增量挂入。
- **与 Phase 3 画布可视化拖拽（`visual-patch`）的无损兼容**：
  - 多页项目下，当用户在编辑模式拖拽元素或改文案并点击“保存微调”生成 `Vn+1` 时，**不得丢弃 `versions/v{N}/src/` 退回单文件**。
  - 具体做法：将 `versions/v{N}/src/` 完整拷贝至 `versions/v{N+1}/src/`，把本次可视化微调的位移/尺寸/文案补丁增量写入 `src/visual_overrides.js`（并在 `src/index.html` 末尾引入），随后重新调用 `bundle_local_workspace_html()` 生成 `versions/v{N+1}/index.html`。这样既保留拖拽成果，又 100% 保持模块化源码隔离。

---

## 二、模块一：预置多格式素材池与 `.svg` 全链路支持（US-1、US-2、US-7）

### 2.1 预置 MRI 素材与用法描述配置
复用现有 `backend/app/preset_assets/` 与 `backend/app/seed_elements.py`，本期**不做前端素材上传 UI**，采用服务端预置配置：
- 新增目录 `backend/app/preset_assets/mri_auto_protocol/`，内置本次 8 个 MRI 专题素材：
  - 矢量图（原样保留 `.svg`）：`联影Logo.svg`、`脑子图标.svg`
  - 透明切图（`.png`）：`技师头像@2x.png`、`文件夹贴图@2x.png`、`规则文件贴图@2x.png`、`老奶奶单独抠图@2x.png`
  - 局部视觉图：`ren.jpg`（种子入库时无损转为 `.png` 统一光栅管线）、`蓝光.png`
- 在 `seed_elements.py` 新增 `MRI_PRESET_SPECS` 幂等种子定义，每项显式配置 `name`、`category`、`appearance_desc`、`effect_desc`、`interaction_desc`：
  - 例：`蓝光.png` 在 `effect_desc` 明确标注 *“黑底径向蓝光素材，叠加在人体轮廓上方时请使用 `mix-blend-mode: screen` 与局部部位遮罩，严禁直接显示黑色底框”*。
  - 例：`ren.jpg` 在 `effect_desc` 明确标注 *“人体轮廓底图，按比例置于手动全屏左侧扫描部位区，支持与蓝光高亮层叠加”*。
- **边界**：不做运行时自动抠图/去背。

### 2.2 全链路 `.svg` 资产支持（仅引用、禁抄源码，向后兼容历史 `.png`）
当前代码库在存储、路由、挂载与打包环节均假设资产扩展名为 `.png`，需做 4 处最小化扩展：

1. **存储与解析（`backend/app/storage.py`）**：
   - 新增 `save_immutable_element_svg(svg_bytes: bytes) -> tuple[str, Path, int]`：计算 SHA-256，以 `<NAS>/elements/<sha>.svg` 原子落盘（同时校验 `<svg` 根元素、拒绝内嵌 `<script>` 以防 XSS）。
   - 新增 `resolve_element_asset_path_and_ext(user_ldap, project_id, image_hash) -> tuple[Path, str]`：按 `.png` → `.svg` 顺序解析实际落盘路径并返回扩展名（`"png"` 或 `"svg"`），历史 `.png` 资产 100% 兼容。
   - `prepare_run_element_snapshot()` 挂载所选元素时，按实际扩展名拷贝到 `.context/elements/<hash>.<ext>`，并在 `manifest.json` 写入 `file_ext`、`local_image_path` 与 `export_asset_path`（`./assets/<hash>.<ext>`）。
2. **静态资产服务（`backend/app/main.py`）**：
   - 图元预览与运行时资产路由按扩展名返回 `media_type="image/svg+xml"`（`.svg`）或 `"image/png"`（`.png`），支持 `/api/assets/{hash}` 与 `./assets/{hash}.svg`。
3. **校验与离线导出（`backend/app/validator.py`）**：
   - 将 `_ELEMENT_ASSET_RE` 从 `\.png` 扩展为 `\.(png|svg)`，在 `normalize_asset_paths()` 中保留原扩展名，规范化为 `./assets/<hash>.<ext>`。
   - 更新 `build_offline_export_package()`：遍历所有引用哈希，按实际扩展名把 `assets/<hash>.png` 与 `assets/<hash>.svg` 一并打包进 `{project}_V{n}_offline.zip`。
4. **Prompt 硬约束（`backend/app/runners/cc_cli.py`，对齐 `0722e2f` 两层拆分）**：
   - 渲染挂载素材清单时，同时输出素材名称、实际扩展名对应的 `export_asset_path` 及 `appearance_desc / effect_desc / interaction_desc`（且即使仅勾选设计稿未选图元时也必须注入参考图清单）。
   - **SVG 仅引用红线落入冻结契约 `_GEN_SECURITY_CONTRACT`**：明确要求所有预置 `.svg` 素材**一律通过 `<img src="./assets/<hash>.svg">` 引用，严禁将预置 `.svg` 的 XML/Path 源码拷贝进 HTML 或 JS 中**——挂在只读契约段中，既保证用户自定义 `gen_extra_prompt` 不会误覆盖红线，也在设置页只读契约栏可见。

---

## 三、模块二：单项目多设计稿池与多图上下文（US-3）

### 3.1 数据模型与持久化（`models.py` / `database.py`）
新增 `ProjectDesign` 表（`project_designs`），实现 1 项目对 N 设计稿的持久化管理：

| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `id` | `String(36)` PK | UUID |
| `project_id` | `String(36)` FK (`projects.id`, cascade delete) | 所属项目 ID |
| `name` | `String(120)` | 设计稿名称（默认取去掉扩展名的文件名，支持重命名） |
| `image_hash` | `String(64)` | SHA-256，复用项目 NAS `sources/<hash>.png` 去重存储（保留原始 4K 清晰度） |
| `width` / `height` | `Integer` | 原始像素宽高（如 `3840 × 2400`） |
| `sort_order` | `Integer` | 展示排序（按上传顺序递增） |
| `created_at` | `DateTime` | 上传时间 |

### 3.2 REST API（`main.py` / `schemas.py`）
- `GET /api/projects/{project_id}/designs`：返回该项目所有设计稿列表（含 `id`, `name`, `image_hash`, `width`, `height`, `image_url`, `created_at`）。
- `POST /api/projects/{project_id}/designs`：接受 `multipart/form-data`（支持多文件 `files: list[UploadFile]` 批量上传），校验 PNG/JPG/WebP，原图存至项目 `sources/<hash>.png` 并写入 `project_designs`。
- `PATCH /api/projects/{project_id}/designs/{design_id}`：重命名设计稿（`{ "name": "..." }`）。
- `DELETE /api/projects/{project_id}/designs/{design_id}`：删除设计稿记录。

### 3.3 多参考图挂载与 1920px 轻量视觉副本（`schemas.py` / `run_manager.py` / `storage.py`）
- `RunCreateRequest` 新增 `reference_image_hashes: list[str] = Field(default_factory=list, max_length=12)`（保留旧字段 `reference_image_hash` 合并去重，向后兼容）。
- `prepare_run_element_snapshot()` 挂载多张设计稿时：
  - NAS 始终保留原始 4K PNG 供前端放大预览；
  - 挂载到 `.context/elements/ref_01.png`、`ref_02.png`… 喂给 Claude Code 读取时，若长边超过 `1920px`，自动等比缩放生成长边上限 `1920px` 的轻量副本（显著降低多张 4K 图的视觉 token 消耗与超时风险），同时在 `manifest.json` 的 `reference_images` 中记录原始分辨率与设计稿名称。
  - 保留 `manifest["reference_image_path"]` 指向首图并提取 `canvas_skeleton`，确保单页链路零破坏。

---

## 四、模块三：多页生成 Harness 契约与防改坏机制（US-4、US-5）

### 4.1 多页模块化代码契约与元素一致编号（`backend/app/runners/cc_cli.py`）
对齐 `0722e2f` 的 Prompt 分层（`_default_gen_rules_prompt()` 可编辑规则段 + `_GEN_SECURITY_CONTRACT` 只读安全/离线/SVG 契约段），当 `generation_mode == "multi_screen"` 时，在冻结契约之后作为**运行时多屏协议段**独立追加以下模块化规范（不受用户改写 `gen_extra_prompt` 影响，且单页模式零入侵）：

```text
workdir/
├── index.html          # 持久外壳（如顶部工作站栏）+ #view-root / #modal-root + 按序 <script src>
├── styles.css          # 全局 Design Tokens、外壳与通用弹窗遮罩样式
├── state.js            # 共享 Mock Store + activeView / subPath / overlayStack + renderApp()
├── views/              # 每个主视图或父子钻取层独立 1 个文件
│   ├── autoScan.js
│   ├── manualScan.js
│   └── ruleLibrary.js
├── modals/             # 每个弹窗或双窗并排独立 1 个文件
│   ├── createFolder.js
│   ├── ruleEditor.js
│   └── protocolManager.js
├── visual_overrides.js # （可选）可视化拖拽保存的覆写补丁，避免破坏模块化源码
└── app.js              # 入口初始化与顶栏全局事件绑定
```

- **三种层级在 `state.js` 中的统一表达**：
  1. **同级主视图**：切换 `state.activeView`（共享 `index.html` 顶部栏）。
  2. **父子钻取**：维护 `state.subPath` / `state.currentFolderId` 与返回栈，支持面包屑回退。
  3. **弹窗叠加与双窗并排**：维护 `state.overlayStack` 数组（支持同时挂载多个并排窗口，如 `['ruleEditor', 'protocolManager']`），关闭或保存时回写 `state` 并重绘。
- **源码级一致元素编号（溯源定位契约）**：
  - 为解决 JS 动态渲染弹窗元素仅在浏览器运行时生成临时 `pf_dyn_N`、导致 Agent 无法在源码中 `Grep` 溯源的问题，强制要求 `index.html`、`views/*.js`、`modals/*.js` 中所有关键交互与结构元素（按钮、卡片、表单项、列表容器、弹窗根）**在源码中显式携带唯一且稳定的语义标识 `data-pf-component="<模块_语义名>"`**（如 `data-pf-component="topbar_quick_save_btn"`、`data-pf-component="rule_editor_open_protocol_mgr_btn"`）。
  - 结合 `visualEditBridge.ts` 优先上报 `data-pf-component` 的既有逻辑，实现“画布点选 → 源码 1-to-1 精准定位”。

### 4.2 画布点选增量防退化与版本回退续聊说明
- **点选增量保护**：当本轮同时存在 `target_components` 与新的 `reference_images` 时，Prompt 强化：先 `Read` `index.html` 与 `state.js`，仅新建/编辑对应 `views/*.js` 或 `modals/*.js` 并将事件绑定到选中的 `data-pf-component` / `data-pf-id` 锚点，**严禁重写未涉及的其他 `views/*.js` 文件**。
- **版本回退上下文衔接（沿用现有设计）**：保留 `--resume <session_id>` 多轮续聊不强清上下文；当检测到 `baseline_version < latest_version`（发生了版本回退）时，在 Prompt 顶部注入一行明确声明：*“【基线回退提示】用户已将工作区代码回退至 V{baseline_version}，之前更新版本中的修改已撤销，请以当前磁盘中的最新代码为准继续执行本次修改。”*

### 4.3 多文件版本快照与无损回退（`backend/app/storage.py` / `run_manager.py`）
- **提交时**：始终写入打包校验后的 `versions/v{N}/index.html`；若工作区存在模块化源码（`state.js`、`views/`、`modals/` 等），同时原子快照至 `versions/v{N}/src/`（排除 `.context/`）。
- **启动/回退时（`sync_baseline_to_workdir`）**：若 `versions/v{N}/src/` 存在，清理 `workdir` 旧源码文件后完整恢复 `src/`；否则沿用 Phase 3 仅同步 `index.html`。

---

## 五、模块四：前端极简交互与双模式清晰化（US-3、US-4、US-6）

### 5.1 项目设计稿池与微引导（`ChatTracePane.tsx` + `api.ts` + `types.ts`）
不增加页面类型表单，在输入框上方以紧凑工具条集成：
- **设计稿池条**：支持 `+ 上传设计稿`（批量多选 8 张 PNG）、悬停/点击大图预览、内联重命名与删除、点击勾选本轮参考图。
- **两处微引导**：
  - 空项目首屏引导（`versions.length === 0`）：*“建议先勾选 1 张主界面设计稿搭建顶栏与主框架，后续再逐步点选按钮叠加子页与弹窗”*。
  - 多选软提示（`selectedDesignHashes.length > 3`）：*“单轮建议勾选 2~3 张设计稿以获得最佳效果”*（不拦截提交）。
- **统一上下文区**：画布点选目标芯片、勾选设计稿芯片、勾选预置素材芯片并列展示，勾选时不清空画布选中态。

### 5.2 素材面板 `.svg` 预览与用法展示（`ElementLibraryModal.tsx`）
- 支持 `.svg` 与透明 `.png` 预览（浅棋盘格底纹），卡片展示用法描述，便于分辨 `ren.jpg`、`蓝光.png`、`联影Logo.svg` 等。

### 5.3 演示模式 ↔ 编辑模式分段切换（`PreviewCanvas.tsx`）
- 将工具栏原有 `可视化拖拽 / 退出拖拽编辑` 按钮升级为直观的 **`演示模式 | 编辑模式`** 分段开关，沿用 `postMessage` 原地激活探针机制，同一版本切换不刷新 iframe、深层弹窗状态原样保留；生成新版本 `Vn+1` 回到默认首页（不做跨版本自动跳转）。

---

## 六、分阶段实施计划与测试策略

| 里程碑 | 核心交付范围 | 涉及核心文件 | 验证方式 |
| :--- | :--- | :--- | :--- |
| **M1：后端底座**（✅ 已合入 `7c04341`） | `.svg` 全链路存储/路由/打包 + MRI 预置素材与用法描述种子 + `project_designs` 表/API + 多图 1920px 轻量挂载 + `versions/v{N}/src/` 快照与回退 + `visual-patch` 保留 `src/` 覆写 | `preset_assets/mri_auto_protocol/*`, `seed_elements.py`, `models.py`, `schemas.py`, `storage.py`, `validator.py`, `visual_editor.py`, `main.py`, `run_manager.py` | 新增 `pytest` 单测覆盖 SVG 校验与离线 zip 打包、多设计稿 CRUD、多文件 `src/` 快照与回退；既有 15 个单测全绿 |
| **M2：双轨 Harness**（待推进，基于 `5370dd4`） | 一页/多页自动判定 + 基于 `0722e2f` 分层接入多页模块化运行时协议与源码级 `data-pf-component` 编号 + SVG 仅引用红线并入 `_GEN_SECURITY_CONTRACT` + 回退基线提示 | `run_manager.py`, `runners/base.py`, `runners/cc_cli.py` | 补齐 Prompt 装配单测（单页零变更、多页正确注入 `reference_images` / 编号规范 / SVG 禁抄源码 / 回退提示） |
| **M3：前端交互与验收** | `ChatTracePane` 设计稿池与微引导 + `ElementLibraryModal` SVG 预览 + `PreviewCanvas` 演示/编辑分段开关 + 8 张 MRI 稿端到端验收 | `api.ts`, `types.ts`, `App.tsx`, `ChatTracePane.tsx`, `ElementLibraryModal.tsx`, `PreviewCanvas.tsx` | 前端 `npm run build` / TypeScript 零报错 + 按 SFS 四节 E2E 清单用 8 张 MRI 稿零手改跑通验收 |
