# 团队共享设计稿库与迭代分支融入 — 验收标准与放行清单（04-Acceptance）

> **文档路径**：`docs/design-library/04-Acceptance.md`  
> **版本**：v1.1（已完成独立冷审修订）  
> **前置基线**：`01-US.md`、`02-SFS.md`、`03-DesignSpec.md`（v1.1）

---

## 一、实施里程碑规划

| 阶段 | 范围 | 核心交付 |
| :--- | :--- | :--- |
| **M1：后端设计稿库与共享存储** | 4 张 SQLite/PG 双库兼容表、`runs` 表视口列迁移、NAS `assets/designs/`、`/api/design-library/*` 接口、4 处 `resolve_reference_design_path` 替换 | 后端接口与单元测试全绿 |
| **M2：迭代管线修复与 Prompt 契约** | `build_baseline` 统一判据、单一有序数组 `reference_designs`、跳过黑边/标尺、`cc_cli` 两处冲突文案清理、`retry_run` 视口与软删恢复 | 管线回归与 Prompt 契约测试全绿 |
| **M3：前端 UI 与全链路联调** | `DesignLibraryModal`、`TopBar` 入口、`ChatTracePane` 设计稿双通道挂载、`App.tsx` 状态机级联清理与互斥守卫、`DesignDeconstructModal` 联动 | 前端构建 0 报错 + 端到端冒烟通过 |

---

## 二、自动化测试验收（合并前必过）

### 2.1 后端单元测试（新增 `backend/tests/test_design_library.py`）
1. **目录、版本与存储安全**：
   * `test_design_library_crud_and_uncategorized`：创建/重命名/软删项目与文件夹，验证 `folder_id IS NULL` 未分类归档、删除非空文件夹移至未分类，及 SQLite/PG Partial Unique Index 定义合规。
   * `test_design_asset_version_autoincrement_and_sha256_409`：并发追加版本不撞号（`v1, v2, v3`）；重复上传同图触发 `409`，传 `force=true` 成功落库。
   * `test_design_library_soft_delete_and_permissions`：全员可读/新建/追加新版，非创建人/上传人软删返 `403`；软删后历史图片下载仍返 `200` 且返回 `Cache-Control: private`。
   * `test_deconstruct_extract_and_crop_from_shared_library`：共享设计稿库中的 `image_hash` 调用拆图元提取（`main.py:1524`）与裁切（`main.py:1618`）正常返回 `200`（不 404）。
   * `test_validator_rejects_design_hash_embedded_as_asset`：验证 `resolve_project_asset_image_path_and_ext` 绝不 fallback 到 `assets/designs/`，拦截 AI 将设计稿原图当 `<img src="./assets/<hash>.png">` 嵌入。
2. **管线与 Prompt 契约回归测试**：
   * `test_revise_with_png_preserves_non_default_viewport`：已有 `506×1086` 页面挂 PNG 做 `revise`，后端保留原视口且跳过 V0 RSI。
   * `test_redesign_with_png_uses_full_page_build_not_incremental`：V1 页面执行 `mode="redesign"` + PNG 时，`build_baseline == 0`，走 `1920×1200`、限 1 张、启用整页预处理，不误入 `is_branch_integration`。
   * `test_mixed_library_and_temp_refs_preserve_exact_order`：`[临时图, 库图, 临时图]` 混排提交时，`图 1 / 图 2 / 图 3` 顺序与真实稿件名完全保留（不触发 `insert(0, "主设计稿")`）。
   * `test_incremental_stage_skips_canvas_fit_and_ruler`：`build_baseline > 0` 暂存参考图时，`manifest` 不含 `canvas_fit`、`design_spec`、`reference_ruler_path`。
   * `test_cc_prompt_incremental_branch_contract`：`_is_branch_integration_ctx=True` 时，Prompt 头部（`124-127`）与尾部（`361-367`）均不含「唯一视觉标准」，包含基线冻结红线与 `图 1 / 图 2 / 图 3` 映射。
   * `test_retry_run_preserves_viewport_order_and_soft_deleted_version`：重试无参考图非标视口 Run（从 `Run.viewport_width/height` 恢复）与已软删设计稿版本的多图 Run 均正常成功。
   * `test_list_page_runs_batch_fills_latest_version_num`：`GET /api/pages/{page_id}/runs` 直接返回只读 `latest_version_num`，无 N+1 查询。
3. **既有回归**：`test_phase5_mastergo.py`、`test_codex_minimal_runner.py`、`test_mvp_suite.py` 全量通过。

### 2.2 前端构建校验
* `frontend` 目录执行 `npx tsc --noEmit && npm run build` 零报错。

---

## 三、功能与边界验收清单（AC-01 ~ AC-12）

| 编号 | 对应 US/SFS | 验收项 | 通过标准 |
| :--- | :---: | :--- | :--- |
| **AC-01** | US-01 / F-01 | 跨用户共享与入口 | `TopBar`「设计稿库」入口可见；用户 A 上传至「项目 X / 文件夹 Y」，用户 B 登录立即可见并可引用 |
| **AC-02** | US-01 / F-01 | 两级目录与未分类 | 支持自建项目/文件夹、重命名、移动、删除非空文件夹移至「未分类」及跨文件夹搜索 |
| **AC-03** | US-02 / F-02 | 版本递增与 SHA-256 查重 | 同稿件追加新版自动 `v2 / v3` 并标 `最新`；传同图触发 `409` 提示且支持强制另存 |
| **AC-04** | US-02 / F-03 | 并排对比与不可变 | 支持任意两版左右并排 + 1:1 放大对比；软删后历史 Run 气泡图片与离线导出不断链 |
| **AC-05** | US-03 / F-04 | 对话双通道挂载 | `[设计稿]` 支持从库选图和本地临时上传（及拖拽/粘贴），默认不入共享库；`flow` 页禁用三按钮 |
| **AC-06** | US-03 / F-04 | Prompt 零覆写与级联清理 | 挂载设计稿或拆图元带入已有页时不覆写 `promptDraft`；移除带拆解结果的源图时级联清理 `privateAssets` 与 `sharedPlacements` |
| **AC-07** | US-03 / F-05 | 视口与 `redesign` 隔离 | `506×1086` 已有页挂 PNG 迭代保持原视口；V1 页切 `redesign` 走全页重建并限 1 张 |
| **AC-08** | US-03 / F-05 | 多图分支与画布选点并存 | 在已有 Demo 上点选画布按钮 + 挂 2~3 张分支图描述流转，生成后原主界面与旧交互完好、新分支可用 |
| **AC-09** | US-03 / F-05 | V1 与 V2+ 管线隔离 | 空页挂 1 张 PNG 走 V1 重建（`1920×1200` + RSI）；已有页挂 PNG 确定性跳过 RSI 且不加黑边 |
| **AC-10** | US-04 / F-06 | 拆图元直连与溯源 | 设计稿库一键进「拆图元」提取/裁切正常（不 404），带入对话后气泡保留 `稿件名 · vN` |
| **AC-11** | US-04 / F-06 | 历史气泡零 N+1 新版提示 | 引用 `v2` 后设计师上传 `v3`，刷新页面气泡直接显示 `已有新版 v3`，Network 无 N+1 资产请求 |
| **AC-12** | US-05 / F-07 | MasterGo 双向互斥 | 已绑 MasterGo 置灰三按钮；已有设计稿再导入或**恢复** MasterGo 快照均弹确认框 |

---

## 四、合入放行门禁（Merge Gate）
1. `docs/design-library/` v1.1 四件套文档齐备并随分支入库。
2. 后端 `test_design_library.py` 与既有 MasterGo/Codex/MVP 回归全部通过。
3. 前端 `npx tsc --noEmit && npm run build` 零错误。
4. 在 Debian 环境完成 2 组实测冒烟：① 用户 A 上传 `v1 → v2`、用户 B 选用并排对比并一键拆图元；② 在已有 MasterGo `506×1086` Demo 上点选按钮 + 挂载 2 张 PNG 分支图完成增量迭代且视口与原交互零破坏。