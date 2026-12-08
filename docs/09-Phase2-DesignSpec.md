# 智能交互需求管理平台 — Phase 2.0 / 2.1 Design Specification（v1.1）

> **版本与状态**：v1.1（2026-12-06 · 对应 [07-Phase2-详细UserStory.md](file:///E:/GHK/Code/RequirementPlatform/docs/07-Phase2-详细UserStory.md) v2.1 与 [08-Phase2-SFS软件功能规格说明书.md](file:///E:/GHK/Code/RequirementPlatform/docs/08-Phase2-SFS软件功能规格说明书.md) v1.1，新增 Phase 2.1 `F2.4` / `F2.5` 技术设计）  
> **工程基线**：基于现有 [04-Phase1-DesignSpec.md](file:///E:/GHK/Code/RequirementPlatform/docs/04-Phase1-DesignSpec.md)（v1.0）极简增量演进，遵循单仓 Monorepo、单根 `.env`、单一锁定栈（`Claude Code CLI` + `Claude Sonnet`）与严格脱敏规范。

---

## 1. 增量架构总览

### 1.1 系统架构叠加（零新容器 · 零新中间件）
Phase 2.0 **不新增数据库服务、不新增文件存储介质、不启动 `cc_cli` 做拆解**：仅在前端增加 1 个独立宽屏模态工作台 [DesignDeconstructModal.tsx](file:///E:/GHK/Code/RequirementPlatform/frontend/src/components/DesignDeconstructModal.tsx)，后端新增 1 个高内聚模块 `backend/app/deconstruct.py`，并让现有图片资产解析同时识别「项目私有裁片」与「全局共享图元」。

```mermaid
flowchart TD
    classDef p2 fill:#e8f7f0,stroke:#1f8a5b,stroke-width:2px,color:#134e34
    classDef p1 fill:#f4f7fa,stroke:#5b738b,stroke-width:1.5px,color:#1f2d3d

    subgraph Client["浏览器端 (React 18 + TypeScript + Vite)"]
        Chat["ChatTracePane.tsx\n增加「拆解图元」入口 + 私有 Asset 标签"]:::p1
        Lib["ElementLibraryModal.tsx\n增加「从设计稿拆图元」入口 + 5项属性展示"]:::p1
        DeconModal["DesignDeconstructModal.tsx (P2 新增)\n上传 + AI 粗拆/手工拉框 + 叠框微调 + 5项属性 + 双出口"]:::p2
        Preview["PreviewCanvas.tsx\n隔离沙箱预览 (100% 复用)"]:::p1
    end

    subgraph Backend["FastAPI 单容器 (backend/app/)"]
        Auth["auth.py & crypto.py\nLDAP + Fernet BYOK 解密"]:::p1
        Main["main.py\n挂载 /deconstruct/* 5 个轻量端点"]:::p1
        DeconPy["deconstruct.py (P2 新增)\n图片安全归一化 + httpx 调 /v1/messages + Pillow 无损裁剪"]:::p2
        RunMgr["run_manager.py (复用 + 轻扩展)\n合并私有 Asset 与共享图元注入 .context/elements/"]:::p1
        Storage["storage.py (复用 + 轻扩展)\nresolve_project_asset_image_path()"]:::p1
        Validator["validator.py (复用 + 轻扩展)\n支持自定义 resolver 校验/内联/ZIP打包"]:::p1
    end

    subgraph Infra["宿主机 SSD / 共享 NAS / DB / 内网网关"]
        DB["PostgreSQL / SQLite\n(原 6 表不变，仅 elements 加 5 个可空列)"]:::p1
        NAS["共享 NAS\nassets/elements/ + workspaces/{uid}/{pid}/deconstruct/"]:::p1
        SSD["SSD 工作区\n/data/work/{uid}/{pid}/.context/elements/"]:::p1
        GW["内网 New API 网关 (/v1/messages)"]:::p1
        CLI["Claude Code CLI (仅生成 Demo 时使用)"]:::p1
    end

    Chat --> DeconModal
    Lib --> DeconModal
    DeconModal -->|"image / extract / crop / promote"| Main
    DeconModal -->|"只读搜索已有 elements"| Main
    DeconModal -->|"带入私有裁片回对话"| Chat
    Chat -->|"POST /runs (附带 private_assets)"| Main

    Main --> DeconPy
    Main --> RunMgr
    DeconPy -->|"解密 BYOK"| Auth
    DeconPy -->|"httpx 纯视觉请求 (无工具权限)"| GW
    DeconPy -->|"读写正像与私有裁片"| Storage
    RunMgr --> Storage
    RunMgr --> Validator
    RunMgr --> CLI
    CLI --> GW
    Storage --> NAS
    Storage --> SSD
    Main --> DB
    Main --> Preview
```

### 1.2 端到端数据流并轨图

```mermaid
flowchart LR
    subgraph P2["P2 拆图元子流程 (不占 Vn 与项目锁)"]
        U["上传静态设计稿"] -->|"魔数/流限/EXIF/sRGB"| SRC["NAS workspaces/{uid}/{pid}/deconstruct/sources/{norm_hash}.png"]
        SRC -->|"可选: 1次 httpx 粗拆\n或纯手工画框兜底"| EDIT["前端 SVG 叠框微调\n+ 5项属性 + 可选关联共享 elements"]
        EDIT -->|"Pillow 从正像无损裁剪"| CROP["NAS workspaces/{uid}/{pid}/deconstruct/crops/{crop_hash}.png"]
        CROP -->|"辅出口: 手动点击精选入库"| ELM["写入全局 elements + NAS assets/elements/{hash}.png"]
        CROP -->|"主出口: 带入本次对话"| PRIV["挂载回 ChatPane\n(仅本轮私有 Asset, 不写 elements)"]
    end

    subgraph P1["P1 主生成与交付流 (100% 复用)"]
        ELM -->|"手选/自动匹配"| MANIFEST["SSD .context/elements/manifest.json\n+ ./assets/{hash}.png"]
        PRIV -->|"连同 bbox_rel 与 5项属性"| MANIFEST
        MANIFEST --> CC["Claude Code CLI 生成多文件代码"]
        CC --> VAL["validator.py 合并内联 + 无外链校验"]
        VAL --> VER["NAS versions/v{N}/index.html"]
        VER --> PREV["在线 Base64 内联预览\n(resolve 私有 crops + 全局 elements)"]
        VER --> ZIP["统一 offline.zip 打包\n(resolve 私有 crops + 全局 elements)"]
    end
```

---

## 2. 数据库平滑演进（零新表 · 兼容迁移）

延续 [models.py](file:///E:/GHK/Code/RequirementPlatform/backend/app/models.py) 既有 **6 张表**架构，**不新增表**：

### 2.1 `SharedElement`（`elements` 表）平滑增量 5 个可空列
| 列名 | 类型 | 默认值 / 约束 | 用途说明 |
| :--- | :--- | :--- | :--- |
| `appearance_desc` | `Text` | `nullable=True` | 外观视觉描述（兼容旧数据为空时前端展示/回退 `purpose` 或 `description`） |
| `effect_desc` | `Text` | `nullable=True` | 悬停、选中、阴影、状态动效等效果描述 |
| `interaction_desc` | `Text` | `nullable=True` | 点击、过滤、弹窗等交互方式说明 |
| `base_width` | `Integer` | `nullable=True` | 组件标准基础宽度（px） |
| `base_height` | `Integer` | `nullable=True` | 组件标准基础高度（px） |

- **迁移方式**：沿用 [database.py](file:///E:/GHK/Code/RequirementPlatform/backend/app/database.py#L70-L105) 既有启动自愈模式，在 `sqlite_migrations["elements"]` 与 PostgreSQL `pg_ddls` 中加入幂等 `ALTER TABLE elements ADD COLUMN ...`（不破坏现有线上库数据）。

### 2.2 `Run.element_snapshots_json` 结构向后兼容扩展
`Run.element_ids` 继续只存共享 `elements` ID（确保统计与剔除逻辑零破坏）；`Run.element_snapshots_json` 数组中的每一项支持通过 `source` 字段区分来源：
```json
[
  {
    "element_id": "elm_preset_search",
    "source": "shared",
    "name": "搜索框",
    "category": "检索控件",
    "image_hash": "9cef37...",
    "description": "...",
    "auto_matched": true
  },
  {
    "element_id": "crop_a1b2c3d4",
    "source": "private_crop",
    "name": "序列参数卡片",
    "category": "设计稿拆解",
    "image_hash": "7f8e9d...",
    "appearance_desc": "深蓝灰背景卡片，右上角带编辑图标",
    "effect_desc": "悬停边框微亮",
    "interaction_desc": "点击打开序列参数编辑抽屉",
    "base_width": 420,
    "base_height": 260,
    "bbox_rel": { "x_pct": 62.5, "y_pct": 18.0, "w_pct": 29.1, "h_pct": 28.8 },
    "auto_matched": false
  }
]
```

---

## 3. NAS 存储布局与统一 `./assets/{hash}.png` 穿透设计

### 3.1 新增项目私有目录（`backend/app/storage.py`）
在已有 `<NAS>/workspaces/{user_ldap}/{project_id}/versions/` 同级目录下扩展项目私有拆解空间：
```text
<NAS>/
├── assets/elements/
│   └── {sha256}.png                     # 全局共享图元 Blob（仅手选/精选入库写入）
└── workspaces/{user_ldap}/{project_id}/
    ├── versions/v{N}/index.html         # 不可变版本快照（P1/P2 共用）
    └── deconstruct/                     # P2 新增：项目私有（随 delete_project_storage 自动级联删除）
        ├── sources/{norm_hash}.png      # 归一化正像原图
        └── crops/{crop_hash}.png        # Pillow 无损裁出的高清私有图元 PNG
```

### 3.2 资产解析穿透（解决“私有裁片不写 `elements` 也能正常预览与导出”）
在 [storage.py](file:///E:/GHK/Code/RequirementPlatform/backend/app/storage.py) 与 [validator.py](file:///E:/GHK/Code/RequirementPlatform/backend/app/validator.py) 做极轻量的统一解析改造：
1. 在 `storage.py` 新增：
   - `get_nas_deconstruct_dir(user_ldap, project_id, kind)`（`kind in ("sources", "crops")`，带 `_assert_safe_segment` + `_assert_within` 校验）；
   - `resolve_project_asset_image_path(user_ldap, project_id, image_hash) -> Path`：优先检查 `workspaces/{uid}/{pid}/deconstruct/crops/{image_hash}.png`，不存在则回退全局 `get_nas_element_image_path(image_hash)`。
2. 在 `validator.py` 为 `validate_html_artifact`、`build_preview_html`、`build_offline_export_package` 增加可选参数 `asset_resolver: Callable[[str], Path] = get_nas_element_image_path`；[main.py](file:///E:/GHK/Code/RequirementPlatform/backend/app/main.py#L963-L1067) 与 [run_manager.py](file:///E:/GHK/Code/RequirementPlatform/backend/app/run_manager.py) 传入项目绑定的 `resolver`。
3. 结果：无论图片在私有 `crops/` 还是全局 `elements/`，Agent 写的 `./assets/{sha256}.png` 在**校验、在线 Base64 预览、离线 ZIP 打包**三个环节全部自动生效、不裂图！

---

## 4. 核心后端新模块设计：`backend/app/deconstruct.py`

### 4.1 `normalize_design_image(raw_bytes: bytes)`
按 SFS 安全底线执行流式校验与正像归一化：
1. **文件体积与真实魔数**：限制 `0 < len(raw_bytes) <= 5 * 1024 * 1024`；通过头部字节检验真实格式为 PNG (`\x89PNG\r\n\x1a\n`)、JPEG (`\xff\xd8\xff`) 或 WebP (`RIFF....WEBP`)。
2. **流式前置尺寸防 OOM**：`Image.open(io.BytesIO(raw_bytes))` 仅先读 Header 检查 `img.size`（**在 `img.load()` 解码像素前**）：
   - `1 <= width, height <= 8192`
   - `width * height <= 25_000_000`
   - `max(width / height, height / width) <= 5.0`（拦截超长滚动图）
   - 若 `getattr(img, "is_animated", False)` 或 `getattr(img, "n_frames", 1) > 1` 直接抛出 `ValueError("不支持动态 WebP 图片")`。
3. **EXIF 正向旋转与 `sRGB` 归一化**：调用 `ImageOps.exif_transpose(img)`，再按 `RGB`/`RGBA` 规范保存为干净的无元数据 PNG 字节流；返回 `(raw_sha256, normalized_sha256, png_bytes, width, height)`。

### 4.2 `extract_components_via_vision(...)`
1. **网关路由与密钥注入**：复用 `config.py` 中的 `settings.llm_gateway_base_url`（自动规范化末尾 `/v1/messages`）与 `settings.locked_model_id`，解密用户 `UserSetting.api_key_encrypted` 作为 `x-api-key` / `Authorization: Bearer` 头。
2. **非可信隔离与请求约束**：使用 `httpx.AsyncClient(timeout=60.0)` 发送标准 Anthropic Messages JSON（`max_tokens=4096`, 无 `tools` 字段，系统提示词明确声明图片内文字仅为视觉数据）；将归一化图片以 Base64 传入。
3. **结构校验与至多 1 次受控修复**：
   - 解析模型返回 JSON（允许剥离 Markdown 代码围栏），校验列表长度 `1..30`，逐项裁剪/校验 `x, y, w, h` 为画布内的合法整数（`0 <= x < x+w <= canvas_w`, `w >= 4, h >= 4`）；
   - 若首次输出非合法 JSON 或字段严重缺失，允许携带报错摘要发起**至多 1 次** JSON 修复请求；仍失败则抛出安全错误（经 `sanitizer.py` 脱敏，绝不泄露密钥或内网路径）。

### 4.3 `crop_design_regions(...)`
从 `workspaces/{uid}/{pid}/deconstruct/sources/{source_hash}.png` 读取归一化正像，校验每项 `rect = (x, y, w, h)` 严格位于画布内且 `w >= 4, h >= 4`，调用 `img.crop((x, y, x + w, y + h))` 输出 PNG 计算 `crop_hash` 并原子写入 `deconstruct/crops/{crop_hash}.png`。

---

## 5. REST API 契约总表（增量端点 + 既有扩展）

### 5.1 新增 `/api/projects/{project_id}/deconstruct/*` 端点
所有端点均执行 `owner_ldap == user.ldap_username` 校验及 `_SAFE_HASH_RE` 校验：

| 方法与路径 | 请求体 / 参数 | 响应模型 | 核心职责与约束 |
| :--- | :--- | :--- | :--- |
| `POST .../deconstruct/image` | `multipart/form-data: file` | `DeconstructImageOut` (`raw_hash`, `source_hash`, `width`, `height`, `image_url`, `size_bytes`) | 校验并归一化设计稿至项目私有 `sources/`，支持相同 `source_hash` 秒传复用。 |
| `GET .../deconstruct/assets/{kind}/{image_hash}.png` | `kind ∈ {"sources", "crops"}` | `FileResponse (image/png)` | 鉴权返回项目私有原图或裁片（仅项目本人可访问）。 |
| `POST .../deconstruct/extract` | `DeconstructExtractRequest` (`source_hash`) | `DeconstructExtractOut` (`items`, `model`, `latency_ms`, `repaired`, `warnings`) | 检查 BYOK 后直调多模态粗拆（≤30 块），支持客户端取消断开时及时释放资源。 |
| `POST .../deconstruct/crop` | `DeconstructCropRequest` (`source_hash`, `items[]`) | `DeconstructCropOut` (`crops[]`) | 批量按坐标从正像无损裁剪 PNG 至项目私有 `crops/`；**不写 `elements` 表**，返回含 `bbox_rel` 与预览 URL 的私有 Asset 列表。 |
| `POST .../deconstruct/promote` | `DeconstructPromoteRequest` (`image_hash`, `name`, `category`, `appearance_desc`, `effect_desc`, `interaction_desc`, `base_width`, `base_height`, ...) | `ElementOut` | 将项目私有 `crops/{hash}.png` 原子拷贝至全局 `assets/elements/` 并在 `elements` 表新建共享记录。 |

### 5.2 既有端点兼容扩展
1. **`POST /api/projects/{project_id}/runs`（`RunCreate`）**：
   - 新增可选字段：`private_assets: list[PrivateAssetIn] = Field(default_factory=list, max_length=12)` 与 `reference_image_hash: Optional[str] = None`；
   - 校验 `len(element_ids) + len(private_assets) <= 12`；存在 `private_assets` 时，校验对应裁片文件确实存在于当前项目 `deconstruct/crops/`，并统一写入 `.context/elements/manifest.json`（连同 `bbox_rel` 与 5 项属性）及工作区 `.context/elements/{hash}.png`。
   - **当前端已传入 `private_assets` 且 `element_ids` 为空时**：`auto_match_elements` 仍可按用户开关工作，优先保留显式带入的私有精准裁片，并写入 `Run.element_snapshots_json`。
2. **`POST /api/elements`、`PATCH /api/elements/{id}`、`ElementOut`**：
   - 增加可选字段 `appearance_desc`, `effect_desc`, `interaction_desc`, `base_width`, `base_height`（全部带默认值兼容现有 Phase 1 调用方）。

---

## 6. 前端架构与组件改造（`frontend/src/`）

| 文件 | 变更性质 | 具体设计要点 |
| :--- | :--- | :--- |
| `components/DesignDeconstructModal.tsx` | **P2 新增** | 独立宽屏模态工作台（`max-w-[92vw] h-[88vh]` 三区布局）：<br>1. **顶栏与上传**：显示数据外发提示、上传原图、实时计时「AI 识别图元」与 `AbortController` 取消按钮、缩放控制；<br>2. **中栏 SVG 画布**：基于归一化 `width × height` 渲染底图 + 叠加框；支持点选、指针拖动平移、8 向手柄缩放、切换「+ 手画框」拉新框、边界钳制（`≥ 4px`）及栈式 Undo/Redo；<br>3. **右栏属性与共享库关联**：编辑名字、外观（含 CSS 裁剪实时缩略图）、效果、交互、基础 Size；内置只读搜索选择器显式替换为已有 `elements`（可一键还原）；<br>4. **底栏双出口**：「带入本次对话生成」（调 `/deconstruct/crop` 后关闭弹窗并将私有裁片挂回对话）与「精选存入共享图元库」（打开轻量分类/命名确认并调 `/deconstruct/promote`）。 |
| `components/ChatTracePane.tsx` | **轻扩展** | 1. 参考图工具栏旁增加「拆解图元」按钮打开 `DesignDeconstructModal`；<br>2. 输入区上方渲染带入的「私有图元 Asset」紧凑 Chip（缩略图 + 名称 + 一键移除），随 `createRun` 作为 `private_assets` 提交。 |
| `components/ElementLibraryModal.tsx` | **轻扩展** | 1. 顶栏增加「从设计稿拆图元」入口；<br>2. 创建/编辑表单与卡片详情区支持展示与维护可选的「外观 / 效果 / 交互 / 基础 Size」字段，兼容旧图元无字段时的平滑展示。 |
| `api.ts` & `types.ts` | **轻扩展** | 补充 `Deconstruct*` 与 `PrivateAsset` TS 类型、5 个 `/deconstruct/*` 请求方法，以及 `createRun` 参数扩展。 |

---

## 7. Phase 2.1 增量设计：`F2.4` 临床图元预置管线与 `F2.5` 拆解自动匹配（自动 Link）

> **核心设计原则**：零新表、零新弹窗/栏位、零额外模型调用轮次；向后 100% 兼容既有 `elements` 表结构、SHA-256 寻址与 Phase 1/2.0 所有 API。

### 7.1 `F2.4`：入口三档图片管线与 8 个临床预置图元

#### 1. 问题与工程目标
同事交付的 8 个临床场景 PNG 原始分辨率高达 `2796×2796 ~ 3588×2312`、单张体积 `3.3 ~ 4.2 MB`。若原样用于图元库列表渲染或直接 Base64 内联进单文件 HTML，会造成列表加载卡顿与单页 HTML 膨胀至 20MB+。借鉴 Figma 在入口层（Ingest）设硬上限（`4096px`）与按需分层交付思路，在 `storage.py` 实现**向后兼容的三档派生管线**：

```text
<NAS>/assets/elements/
├── {sha256}.png              # original：入口归一化原图（最长边 > 4096px 时等比缩至 4096px，SHA-256 以此为准）
├── display/{sha256}.png      # display：最长边 ≤ 1024px 的优化 PNG（供在线 Base64 预览、离线 ZIP 与详情展示，体积降 8~15 倍）
└── thumbs/{sha256}.png       # thumb：最长边 ≤ 320px 的优化 PNG（供图元库卡片与 F2.5 原位对比缩略图）
```

#### 2. `backend/app/storage.py` 增量改造
1. **入口升级 `save_immutable_element_image(raw_bytes)`**：
   - 增加 `ImageOps.exif_transpose(img)` 正向处理；
   - 最长边 `> 4096px` 时改为 `Image.Resampling.LANCZOS` 等比缩放至 `≤ 4096px`（不再因略超 4096 直接报错，保留 `<= 0` 等非法拦截）；
   - 原子写入 `{sha256}.png` 后，立即幂等生成 `display/{sha256}.png`（`MAX_EDGE = 1024`）与 `thumbs/{sha256}.png`（`MAX_EDGE = 320`）。
2. **懒生成自愈函数 `get_nas_element_image_variant_path(image_hash, variant="original") -> Path`**：
   - `variant ∈ {"original", "display", "thumb"}`；
   - 若请求 `display` 或 `thumb` 但派生文件尚不存在（例如 Phase 1 老图元或迁移后），若原图 `{sha256}.png` 存在，则在首次访问时自动从原图实时生成并原子落盘缓存，彻底避免 404。
3. **预览与导出轻量穿透**：
   - `resolve_project_asset_image_path(user_ldap, project_id, image_hash, variant="original")`：私有裁片仍优先读 `deconstruct/crops/{hash}.png`，共享图元按 `variant` 定位；
   - `build_preview_html`（Base64 内联）与 `build_offline_export_package`（离线 ZIP）解析共享图元时默认传入 `variant="display"`，在保证 1024px 高清呈现的同时把单页 HTML 体积压低一个数量级。
4. **图片接口兼容扩展**：
   - `GET /api/elements/{element_id}/image` 新增可选查询参数 `variant: Literal["original", "display", "thumb"] = "original"`（默认 `original` 保证 100% 向后兼容；前端图元库卡片与 `F2.5` 对比区显式传 `?variant=thumb`）。

#### 3. 仓库内置资产目录与 `seed_elements.py` 扩展
- **静态源文件位置**：将 8 张临床图元拷贝并规范命名为英文文件名放入受版本控制的 `backend/app/preset_assets/clinical/`（避免生产容器依赖未打包目录或中文路径编码差异）：
  | 文件名 | 预置图元名称 | 分类 | 核心结构化属性摘要 |
  | :--- | :--- | :--- | :--- |
  | `protocol_done.png` | `协议卡片（完成）` | `临床场景` | 深色磨砂协议卡片，含已完成状态标记、序列名与扫描耗时 |
  | `protocol_done_qc_error.png` | `协议卡片（完成·质控异常）` | `临床场景` | 深色协议卡片带质控告警徽标/边框高亮，点击可查看异常详情或复扫 |
  | `protocol_pending.png` | `协议卡片（待扫描）` | `临床场景` | 待执行态协议卡片，低对比度边框，点击可选中或调整参数 |
  | `protocol_scanning.png` | `协议卡片（扫描中）` | `临床场景` | 进行中态协议卡片，含高亮边框与进度指示，展示当前采集序列 |
  | `mascot_normal.png` | `AI助手形象（正常）` | `临床场景` | 蓝色/青色常态 3D 器灵悬浮形象，用于智能引导与正常状态提示 |
  | `mascot_alert.png` | `AI助手形象（异常告警）` | `临床场景` | 橙红告警态 3D 器灵形象，伴随异常警示光效，点击展开异常排查建议 |
  | `patient_portrait.png` | `患者画像` | `临床场景` | 患者三维/立绘轮廓与体位/线圈示意模块，用于展示扫描部位与体位信息 |
  | `bore_monitor.png` | `检查舱监控画面` | `临床场景` | MRI 检查舱实时监控视频视窗，展示患者在舱状态与安全监测叠加信息 |
- **幂等入库与自愈**：`seed_preset_elements(db)` 同时遍历原有 6 个通用预置 + 新增 8 个临床预置（共 14 个，全部 `is_preset=True, creator_ldap="system"`）。首次启动入库并写入 `appearance_desc / effect_desc / interaction_desc / base_width / base_height`；已有记录时检查 NAS 原图及派生文件，缺失则自动重建自愈。

---

### 7.2 `F2.5`：单次多模态自动匹配（自动 Link）与原位人工裁决

#### 1. 后端单次匹配数据流（`backend/app/deconstruct.py` & `main.py` & `schemas.py`）
不增加额外模型调用轮次，完全复用 `POST /api/projects/{project_id}/deconstruct/extract`：
1. **缩放图绝对像素坐标 + 视觉参考拼图（Contact Sheet）注入（`main.py` → `deconstruct.py`）**：
   - 将设计稿预缩放至最长边 `≤ 1568px` 的精确尺寸 `vw × vh`，在 Prompt 中明确告知 `vw × vh` 并要求模型返回 `bbox: [x1, y1, x2, y2]`（该缩放图上的绝对像素坐标），后端按 `width / vw`、`height / vh` 线性还原至原图整数像素（兼容 `rect: {x, y, w, h}` 兜底）；
   - 查询当前库内有效 `SharedElement`（`is_deleted=False`，按 `is_preset DESC, updated_at DESC` 限 `60` 条），构造精简目录清单；同时使用 Pillow 将前 `24` 条带有效 `thumb` 的图元拼成 **1 张 `4` 列网格、带 `[#1] 名称` 标签的 Contact Sheet PNG**（单张边长 `≤ 1280px`），作为第 2 张 `image` 块随设计稿一同发给 `/v1/messages`（零额外请求轮次）：
     ```json
     [
       {
         "ref_index": 1,
         "id": "elm_...",
         "name": "AI助手形象（正常）",
         "category": "临床场景",
         "appearance_desc": "蓝色常态3D器灵形象..."
       }
     ]
     ```
2. **Prompt 增量约束**：
   - 明确要求组件间尽量互斥、**禁止大容器与内部单卡片套娃重叠**；
   - 要求结合第 2 张图元参考拼图 `[#ref_index]` 与目录文字做真·视觉比对：对同族相似状态图元（如 `完成` vs `完成·质控异常`），须确认角标/边框/颜色完全一致才填写 `matched_element_id`，否则保持 `null`（走紫虚线）。
3. **后端强校验防幻觉**：
   - 构建 `valid_catalog_ids = {item["id"] for item in catalog_elements}`；
   - 解析模型 JSON 时，若 `matched_element_id not in valid_catalog_ids`，强制置 `matched_element_id = None`、`match_confidence = None`、`match_reason = None`；
   - `DeconstructItemOut`（`schemas.py`）新增 3 个向后兼容的可选字段：
     ```python
     matched_element_id: Optional[str] = None
     match_confidence: Optional[Literal["high", "medium"]] = None
     match_reason: Optional[str] = None
     ```

#### 2. 前端原位对比与一键裁决（`frontend/src/components/DesignDeconstructModal.tsx`）
**严格遵守反臃肿红线：零新增弹窗、零新增 Tab、零新增独立栏位**，全部在既有元素上增量完成：
1. **状态字段扩展（`DraftBox`）**：
   - 新增 `autoMatched?: boolean`、`matchConfidence?: 'high' | 'medium' | null`、`matchReason?: string | null`；
   - 收到 `extract` 响应后，若某条 `item.matched_element_id` 在已加载的共享 `elements` 列表中有效存在，自动初始化 `linkedElementId = item.matched_element_id`、`autoMatched = true`；
   - 若用户点击「不准，改用本次新裁片」，置 `linkedElementId = null`、`autoMatched = false`（同时清空 `matchConfidence / matchReason` 显示），立即切回私有裁切路径。
2. **极简视觉语言与默认勾选（方案 A + 减负）**：
   - 顶栏仅保留标题 **「拆解图元」**，安全提示收进工具栏 `i` 图标 hover；去掉所有 `1~5` 字段编号与重复的顶部 `X/Y/W/H` 卡片；
   - **绿色实线框（`#10b981`, solid）**：已匹配/已关联共享图元库（`linkedElementId` 非空）；
   - **紫色虚线框（`#a855f7`, dashed）**：未匹配库内图元的新拆解组件（Todo / 仅本次私有裁片）；
   - **左栏清单与默认勾选**：去掉 `自动命中 / AI / 手工` 文字标签，列表项直接以绿实线 / 紫虚线边框区分状态，删除图标仅悬停显示；`extract` 返回后**默认只勾选所有绿框**，并移除 `10 / 12` 数量上限（`RunCreate` 与 `DeconstructCropRequest` 上限同步放宽至 `100`）。
3. **右栏两态交互与折叠区**：
   - **选中绿框（Done / 已关联）**：展示「原图 vs 图元库」并排对比与动词按钮 **`取消匹配`**；图元名称置灰只读，「图元描述」（置灰）与「坐标与尺寸」均收进默认折叠区；点击 **`取消匹配`** 后转回紫虚线框并立刻解锁名称与描述编辑。
   - **选中紫框（Todo / 临时裁片）**：首屏仅显示可编辑的「组件名称」「外观描述」「交互描述」与主按钮 **`加入图元库`**；「关联已有图元」（人工补漏/改绑，默认折叠）与「更多属性与坐标」均放底部折叠区；点击 **`加入图元库`** 将裁片与改后名称/描述写入 `elements` 与全局 NAS，原地转绿实线并自动勾选。
4. **最终交付输出（底栏唯一出口）**：
   - 底栏删掉重复的批量入库按钮，仅保留已选统计（含绿/紫圆点计数）与唯一主按钮 **`进入 Demo 制作 (N)`**；最终带入已确认共享图元（`runs.element_ids`）+ 私有临时裁片（`runs.element_snapshots_json` 与工作区 `.context/elements/manifest.json`，不污染 `elements` 表）+ 原设计稿参考图。

---

## 8. 测试策略与回归门禁

1. **后端新增单元与集成测试（`backend/tests/test_deconstruct.py`）**：
   - **图片安全归一化**：验证伪造 `.png` 后缀文本报错拦截、动画 WebP 拒收、EXIF 旋转角度图归一化后宽高与方向正确、`> 5MB` 与超大宽高比超限拦截；
   - **Mock 视觉粗拆与 F2.5 自动匹配（AC-215 / AC-216）**：Mock 内网 `/v1/messages` 验证正常 JSON 提取、单次响应中合法 `matched_element_id` / `match_confidence` / `match_reason` 透传、非法/不存在/已软删 `matched_element_id` 自动过滤置 `null`、轻微畸形 JSON 触发至多 1 次受控修复后成功、超 30 块截断/校验，及未配 BYOK 返回 `400`；
   - **F2.4 临床图元预置、自愈与三档派生（AC-213 / AC-214）**：验证启动后 `elements` 表自动包含 14 个只读预置图元（含 8 个「临床场景」）、`?variant=original|display|thumb` 均返回 `200 OK` 且尺寸满足 `≤4096 / ≤1024 / ≤320`、清空 NAS 后重启自愈补齐无 404；
   - **无损裁切与资产隔离**：调用 `/deconstruct/crop` 验证生成高清裁片文件、坐标越界报 `422/400`、且 `SELECT count(*) FROM elements` 保持不变；
   - **精选入库**：调用 `/deconstruct/promote` 验证文件复制到全局 NAS `assets/elements/` 且写入 `elements`（重复相同哈希去重不报错）；
   - **端到端生成、预览与离线导出**：带 `private_assets` 运行 Mock Runner 生成引用 `./assets/{crop_hash}.png` 的 HTML → 验证 `preview` 成功 Base64 内联、`/export` 返回的 ZIP 内包含该私有裁片 PNG 且解包路径完整；
   - **IDOR 防越权**：B 用户访问 A 用户项目 `/deconstruct/*` 与私有图片端点全部返回 `404`。
2. **既有全量回归门禁**：
   - 运行 `pytest -v` 必须保证 Phase 1 既有 **10/10** 用例全部通过；
   - 运行前端 `npm run build`（`tsc -b && vite build`）`0` TypeScript 错误。
