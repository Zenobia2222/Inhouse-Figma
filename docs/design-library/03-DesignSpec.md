# 团队共享设计稿库与迭代分支融入 — DesignSpec（03-DesignSpec）

> **文档路径**：`docs/design-library/03-DesignSpec.md`  
> **版本**：v1.1（已完成独立冷审修订，全部 P0/P1 已闭环）  
> **前置基线**：`01-US.md`（v1.1）、`02-SFS.md`（v1.1）、代码基线 `main` commit `2354adf`

---

## 一、原流程 vs 现流程

### 1.1 原流程（Before：`2354adf` 现状断点）

```mermaid
flowchart LR
    Q[设计师发 PNG 到群里] --> U1[成员各自本地上传]
    U1 --> D[只能走「拆图元」弹窗<br/>showDesignPool=false]
    D --> P[强制覆写 promptDraft]
    P --> R[已有页面挂图仍被覆写为 1920x1200<br/>且注入整页唯一视觉标准]
    R --> B[模型易推倒重写整页 / 破坏原视口]
```

### 1.2 现流程（After：共享设计稿库 + 严格隔离的迭代分支管线）

```mermaid
flowchart TB
    subgraph LIB["全局团队共享设计稿库（DesignLibraryModal）"]
        L1[项目 Project] --> L2[文件夹 Folder / 未分类 NULL]
        L2 --> L3[设计稿 Asset<br/>不可变版本 v1 / v2 / v3]
        L3 --> NAS[NAS 内容寻址去重<br/>assets/designs/sha256.png]
    end

    subgraph ENTRY["右侧 ChatTracePane / 拆图元"]
        E1[点击「设计稿」按钮] -->|从库选择| L3
        E1 -->|本地临时上传| TMP[项目私有 deconstruct/sources/<br/>可选存入设计稿库]
        L3 -->|一键拆图元| DC[DesignDeconstructModal<br/>透传 version_id]
    end

    E1 --> G{build_baseline == 0 ?}
    G -->|是：全页构建 V1 / redesign<br/>限 1 张| V1[V0 整页 1:1 重建<br/>1920x1200 + 可选 Visual RSI]
    G -->|否：V2+ 增量分支<br/>1~3 张单一有序数组| V2[is_branch_integration 模式<br/>继承原视口 · 跳过 RSI/黑边/标尺<br/>Edit 局部注入分支 UI]
```

---

## 二、后端数据模型与迁移（`backend/app/models.py`、`database.py`）

沿用 `new_id(prefix)`、`utcnow()`、`String(40)` 主键、`String(64)` 存储 `ldap`/`sha256`、`is_deleted` 软删规范。遗留 `ProjectDesign` 表**保留不动**。

### 2.1 四张新表 Schema（精简掉冗余缓存列，双库兼容）

| 表名 / ORM 类 | 核心字段 | 索引与约束 |
| :--- | :--- | :--- |
| `design_library_projects` (`DesignLibraryProject`) | `id(dlp_*)`, `name(120)`, `description(Text)`, `creator_ldap(64)`, `sort_order(Int=0)`, `is_deleted(Bool=False)`, `created_at`, `updated_at` | `Index("uq_dlp_name_active", "name", unique=True, sqlite_where=text("is_deleted = 0"), postgresql_where=text("is_deleted = false"))` |
| `design_library_folders` (`DesignLibraryFolder`) | `id(dlf_*)`, `library_project_id(FK RESTRICT)`, `name(120)`, `creator_ldap(64)`, `sort_order(Int=0)`, `is_deleted(Bool=False)`, `created_at`, `updated_at` | `ix_dlf_project_active(library_project_id, is_deleted, sort_order)`；`Index("uq_dlf_project_name_active", "library_project_id", "name", unique=True, sqlite_where=text("is_deleted = 0"), postgresql_where=text("is_deleted = false"))` |
| `design_assets` (`DesignAsset`) | `id(das_*)`, `library_project_id(FK RESTRICT)`, `folder_id(FK SET NULL, nullable=True)`, `name(120)`, `creator_ldap(64)`, `is_deleted(Bool=False)`, `created_at`, `updated_at` | `ix_das_folder_active(folder_id, is_deleted, updated_at)`；`ix_das_project_active(library_project_id, is_deleted, updated_at)` |
| `design_asset_versions` (`DesignAssetVersion`) | `id(dav_*)`, `asset_id(FK RESTRICT)`, `version_num(Int)`, `version_label(64)`, `note(Text)`, `image_hash(64, idx)`, `width(Int)`, `height(Int)`, `file_size(Int)`, `uploader_ldap(64)`, `mastergo_url(1024, nullable)`, `is_deleted(Bool=False)`, `created_at` | `UniqueConstraint("asset_id", "version_num", name="uq_design_asset_version_num")`；`ix_dav_asset_active_ver(asset_id, is_deleted, version_num)` |

* **设计说明**：
  * `design_assets.folder_id` 为 `nullable=True`（`NULL` 即「未分类」），删除非空文件夹时将子稿件置 `folder_id = NULL`；全部外键禁止 `CASCADE`，防止误操作物理抹除历史版本元数据。
  * **不建 `latest_version_num / latest_version_id` 冗余列**：列表查询与批量回填直接通过 `ix_dav_asset_active_ver` 索引子查询 `SELECT asset_id, MAX(version_num) FROM design_asset_versions WHERE is_deleted = false GROUP BY asset_id`，彻底消除缓存漂移与竞态。
* **已有 `runs` 表新增视口持久化列（修复 `retry_run` 视口丢失）**：
  * `Run` 模型新增 `viewport_width: Mapped[int] = mapped_column(Integer, default=1920, nullable=False)`、`viewport_height: Mapped[int] = mapped_column(Integer, default=1200, nullable=False)`。
  * 在 `backend/app/database.py` 同步补充 SQLite 与 PostgreSQL 的幂等 `ALTER TABLE runs ADD COLUMN ...` 迁移。

---

## 三、NAS 存储布局与资产解析（`backend/app/storage.py`）

### 3.1 目录布局（精简变体，仅留原图 + 缩略图）

```text
<settings.nas_path>/
  assets/
    elements/                 # 现有共享图元（不变）
    designs/                  # 新增团队共享设计稿（内容寻址，永不在线删除）
      <sha256>.png            # 原图（长边上限 4096px，单文件上限 20MB，EXIF 校正）
      thumbs/<sha256>.png     # 懒生成卡片缩略图（复用现有 320px/480px 变体逻辑）
```

* 在 `storage.py` 显式设置 `Image.MAX_IMAGE_PIXELS = 64_000_000`；`save_immutable_design_image(raw)` 通过 `await asyncio.to_thread(...)` 执行，置于 DB 事务之外。

### 3.2 解析器统一与安全边界
1. **新增 `resolve_reference_design_path(user_ldap, project_id, image_hash, variant="original") -> Path`**：
   * 查找顺序：① 项目私有 `workspaces/<ldap>/<project_id>/deconstruct/sources/<hash>.png` → ② 全局共享 `assets/designs/<hash>.png`（或 `thumbs/<hash>.png`）。
   * **全量替换 4 处硬编码路径**：
     1. `backend/app/run_manager.py:470`
     2. `backend/app/storage.py:997`
     3. `backend/app/main.py:1524`（`extract_deconstruct_components` — 确保从设计稿库直达「拆图元」提取不 404）
     4. `backend/app/main.py:1618`（`crop_deconstruct_regions` — 确保裁切不 404）
2. **严守贴图隔离红线**：`resolve_project_asset_image_path_and_ext`（`storage.py:604-619`）**保持仅查 `crops` → `elements`，绝不追加 `assets/designs/` fallback**，防止 AI 违规把整张参考原图当 `<img src="./assets/<hash>.png">` 嵌入 HTML 逃逸 `validator.py` 校验。
3. **软删不可变**：`resolve_reference_design_path` 与图片下载接口只校验 `_SAFE_HASH_RE` + `_assert_within` + 文件存在性，不校验 DB `is_deleted`。

---

## 四、REST API 契约（`/api/design-library`）

所有接口挂载 `Depends(get_current_user)`。

| 方法与路径 | 说明 |
| :--- | :--- |
| `GET / POST /api/design-library/projects` | 列出未删除项目（含 `folder_count`, `asset_count`）/ 新建项目 |
| `PATCH / DELETE /api/design-library/projects/{project_id}` | 重命名、改描述、排序 / 软删（仅 `creator_ldap`） |
| `GET / POST /api/design-library/projects/{project_id}/folders` | 列出项目下文件夹 / 新建文件夹 |
| `PATCH / DELETE /api/design-library/folders/{folder_id}` | 重命名、排序 / 软删（仅 `creator_ldap`；支持 `move_assets_to_uncategorized=true` 将子稿件 `folder_id=NULL`） |
| `GET / POST /api/design-library/assets` | 列表与全局搜索（`project_id`, `folder_id`, `uncategorized`, `q`, `scope=all\|mine\|week`）/ `multipart` 新建稿件 v1（内置活跃版本 SHA-256 查重，命中返 `409`，支持 `force=true`） |
| `GET / PATCH / DELETE /api/design-library/assets/{asset_id}` | 详情 + 全部未删除版本 / 重命名或移动文件夹（含移至 `folder_id=null`） / 软删（仅 `creator_ldap`） |
| `POST /api/design-library/assets/{asset_id}/versions` | `multipart` 追加新版本（内置 SHA-256 查重，`UniqueConstraint` + `IntegrityError` 最多重试 3 次） |
| `DELETE /api/design-library/versions/{version_id}` | 软删单个版本（仅 `uploader_ldap` 或稿件 `creator_ldap`） |
| `GET /api/design-library/assets/{image_hash}.png?variant=original\|thumb` | 内容寻址静态图片服务，返回 `ETag` + **`Cache-Control: private, max-age=31536000, immutable`**；加入 `main.py:234` `is_quiet_path` 日志静默白名单 |
| `POST /api/projects/{project_id}/references/upload` | #17 轻量临时参考图上传（写项目私有 `deconstruct/sources/<sha256>.png`，上限 `20MB`） |

### `RunCreate` 单一有序数组与 `AttachedElementSnapshot`（`backend/app/schemas.py`）
* **统一有序输入（解决库图与临时图混排丢失顺序）**：
  ```python
  class ReferenceDesignInput(BaseModel):
      source: Literal["library", "temp"] = "temp"
      image_hash: str = Field(..., min_length=64, max_length=64)
      design_version_id: Optional[str] = None
      name: Optional[str] = Field(default=None, max_length=120)
  ```
  `RunCreate` 新增 `reference_designs: list[ReferenceDesignInput] = Field(default_factory=list, max_length=3)`（同时向下兼容旧客户端单图 `reference_image_hash`）。
* **`AttachedElementSnapshot` 扩展字段**：
  * 持久化字段：`design_asset_id`、`design_version_id`、`design_version_num`、`design_name`、`version_label`。
  * **只读动态回填字段（不落库）**：`latest_version_num: Optional[int] = None` —— 由 `GET /api/pages/{page_id}/runs`（`_serialize_run`）收集该页全部 `design_asset_id` 执行**单次批量查询**回填，零 N+1 请求。

---

## 五、生成管线修复与 Prompt 契约（基于 `commit 2354adf` 全量核验）

1. **统一全页构建判据（修复 `mode="redesign"` 前后端分裂）**：
   * 前端 `frontend/src/App.tsx:854-857, 908`：
     ```ts
     const isFullPageBuild = mode === 'create' || mode === 'redesign' || (baseVer === 0 && mode === 'auto')
     const usePngCanvas =
       !isFlow && !isMasterGo && isFullPageBuild && Boolean(effectiveRefs.length || effectivePrivate.length)
     const runViewport = isMasterGo
       ? { width: activeMasterGoBundle!.canvas_width, height: activeMasterGoBundle!.canvas_height }
       : usePngCanvas
         ? VIEWPORT_PRESETS[0]
         : viewport
     ```
     仅当 `usePngCanvas === true` 时才调用 `applyAndPersistPageViewport`；若 `mode === 'redesign'` 且已挂 >1 张参考图，发送前拦截提示先删减至 1 张。
   * 后端 `backend/app/run_manager.py:458-466, 528-529`：
     统一先算 `build_baseline = 0 if mode == "redesign" else effective_baseline`，后续全部逻辑统一看 `build_baseline`：
     * 视口 `1920×1200` 强制覆写：仅 `build_baseline == 0` 且非 MasterGo 的 `screen` 页生效；
     * 数量限制：`build_baseline == 0` 限 **1 张**，`build_baseline > 0` 允许 **1~3 张**有序去重（`dict.fromkeys`）；
     * `prepare_run_element_snapshot(..., incremental=(build_baseline > 0))`。

2. **工作区多图保序与跳过黑边/标尺（`backend/app/storage.py:980-1044`）**：
   * 移除 `storage.py:988-992` 中 `merged_refs.insert(0, {"name": "主设计稿"})` 的硬编码插队逻辑，严格按 `reference_designs` 顺序写入 `reference_design.png`（图 1）、`ref_02.png`（图 2）、`ref_03.png`（图 3），保留真实 `name` 与分辨率。
   * 当 `incremental=True` 时：跳过 `_fit_single_reference`、`extract_rich_design_spec`、`canvas_skeleton` 与 `render_coordinate_ruler_image`；多图场景将 AI 读取副本最大边长收紧至 `1280px`。

3. **`cc_cli.py` 增量分支 Prompt 契约（消除前后矛盾）**：
   * 新增 `_is_branch_integration_ctx(ctx)`：`not is_flow and not is_v0_static and ctx.baseline_version > 0 and has_any_ref and ctx.mode in ("revise", "auto")`。
   * 当 `_is_branch_integration_ctx(ctx) == True` 时：
     * **同时屏蔽两处冲突文案**：① `_build_runtime_execution_spec`（`cc_cli.py:124-127`）中的“4. 纯原稿保真模式 / 唯一视觉标准”；② `cc_cli.py:361-367` 的 `DESIGN_DRAFT_ORIGINAL / 唯一视觉标准`；同时跳过 `canvas_fit` / `design_spec` / `reference_ruler.png`。
     * **兼容模块化与单文件**：同时适配单文件（`Edit index.html`）与 `has_modular_src`（新增/编辑 `modals/*.js` 或 `views/*.js`），严禁 `Write` 整页重写。
     * **按编号列出参考图清单**：`图 1（{name} · {w}×{h}px）: .context/elements/reference_design.png`、`图 2 ...: ref_02.png`、`图 3 ...: ref_03.png`，并允许与 `target_components`（画布选中控件）同时注入。
     * **轻量后置防擦除检测**：在 `run_manager.py` 对比基线与新版本的 `data-pf-logic` 锚点数，若流失 >30% 记录明确 warning 并在执行流提示用户核对。

4. **`retry_run` 视口、多图与已软删历史版本恢复（`backend/app/main.py:1953-2022`）**：
   * 视口优先级：`orig.viewport_width/height` → 旧数据 `reference_design` 快照视口 → `1920×1200`。
   * 从 `original_snapshots` 保序重建 `reference_designs`（完整保留 `design_version_id` 与 `name`）；`start_run` 接收内部参数 `allow_deleted_design_versions=True`，确保历史版本被软删后仍可正常重试。

---

## 六、前端架构与组件改动清单

| 文件 | 改动内容 |
| :--- | :--- |
| `frontend/src/components/DesignLibraryModal.tsx`（新增） | 三栏共享设计稿库弹窗（项目→文件夹/未分类树、缩略图网格、详情抽屉与版本时间线、左右并排对比 + 1:1 放大、上传 `409` 查重提示），支持 `manage` 与 `pick` 模式 |
| `frontend/src/components/TopBar.tsx` | 右侧操作区 `导入 HTML` 左侧新增「设计稿库」常驻入口 |
| `frontend/src/components/PreviewCanvas.tsx` | 空画布 3 卡片下方追加轻量链接 `或从团队「设计稿库」直接选用 →`（新增 `onOpenDesignLibrary` prop） |
| `frontend/src/components/ChatTracePane.tsx` | ① 工具栏新增 `[设计稿]` 按钮与双通道 Popover（从库选 / 本地上传 + 拖拽粘贴）；② `flow` 页统一禁用 `[设计稿]/[图元]/[拆图元]`；③ 附件区展示 1~3 张胶囊、模式徽章与非最新警告；④ 聊天气泡渲染 `[缩略图] 稿件名 · vN` 及只读 `已有新版 v{M}`；⑤ 同步修正放大弹窗（`1545` 行）与 `本轮依据` Tab（`338, 371` 行）的计数与展示 |
| `frontend/src/components/DesignDeconstructModal.tsx` | 空状态新增 `从设计稿库选择`；支持从设计稿库详情页带 `version_id` 直达；统一 `≤ 20MB` 提示文案（`695` 行）；带入对话透传版本元数据 |
| `frontend/src/App.tsx` | ① 将 `referenceImage` 升级为有序数组 `referenceDesigns[]`，拆解关联的 `linkedIds / placements / privateAssets` 内聚到单图对象并在移除时级联清理；② 用 `isFullPageBuild` 修复视口劫持；③ 修复 `onBringToChat` 无条件覆写 `promptDraft`；④ 修复 `loadPageState`（`550-563`）多图保留（`.filter()`）；⑤ `onApplyBundleToChat` 与 `onRecoverMasterGoBundle`（`1385-1391`）统一走带确认框的互斥守卫 |
| `frontend/src/api.ts` & `frontend/src/types.ts` | 新增 `/api/design-library/*`、`/api/projects/{id}/references/upload` 接口及 `ReferenceDesignInput` 类型定义 |
