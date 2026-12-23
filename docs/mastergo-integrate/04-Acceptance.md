# MasterGo 设计直连与极简直出 — 验收标准与放行清单（04-Acceptance）

> **文档路径**：`docs/mastergo-integrate/04-Acceptance.md`  
> **前置基线**：`01-US.md`、`02-SFS.md`、`03-DesignSpec.md`（v2.0）

## 一、阶段状态总览

| 阶段 | 范围 | 状态 |
| :--- | :--- | :---: |
| **M1：MasterGo MCP 离线编译** | Token 加密、链接解析、异步快照编译、PNG/SVG 本地化、限流退避与降级 | 已完成 |
| **M2：Codex 极简直出闭环** | `CodexCLIRunner`、`view_image`、冻结契约 UI、资产反向同步、`copyfile` 兼容 | 已完成 |
| **M3：合并前收口与验收** | 4 项 Code Review 修复（P0/P1/P2）+ 新文档套件落盘 + 全量验收 | 进行中 |

---

## 二、自动化测试验收（合并前必过）

1. **后端单元测试**：在干净运行时目录（不注入冲突 `.env.dev`）下全量通过：
   * `test_phase5_mastergo.py`（含新增 `MAX_MASTERGO_SECTIONS = 80` 拦截单测）
   * `test_codex_minimal_runner.py`（含新增 `.env` 读取 `PROTOFORGE_RUNNER_ENGINE`、禁止 `npm install`/`apply_patch` 契约断言、并发限流错误分类单测）
   * 既有回归套件（含 `test_commit_message.py` 等核心用例）
2. **前端构建校验**：`frontend` 目录执行 `npm run build` 零 TypeScript / 打包报错。

---

## 三、功能与边界验收清单（AC-01 ~ AC-12）

| 编号 | 对应 US/SFS | 验收项 | 通过标准 |
| :--- | :---: | :--- | :--- |
| **AC-01** | US-01 / F-01 | 凭证安全与隔离 | Token 加密落库、前端仅显掩码、可独立更新/清空；API/日志/SSE/Prompt/导出包零明文；跨用户/项目不可见 |
| **AC-02** | US-02 / F-02 | 入口准入与链接解析 | 仅空白 `screen` 页显示入口；正确解析 `https://mastergo.com/...` 与 `mastergo_mcp://`；拒绝非白名单域名、`/goto/`、已有版本页及 `flow` 页 |
| **AC-03** | US-02 / F-02 | 单画板分区上限护栏 | 导入多画板总览容器（如 `1:2392`，483 分区）在拉取前立即拦截并返回 `MASTERGO_TOO_MANY_SECTIONS` 清晰提示 |
| **AC-04** | US-02 / F-03 | 异步状态与失败复用 | 进度轮询正常、取消能中止并清理临时目录；刷新/重启恢复 `READY` 绑定；V1 失败重试不重新请求 MasterGo |
| **AC-05** | US-02 / F-03 | 限流退避与权限降级 | 遇 `10001` 按 `retryAfter` 自动退避（最多 2 次、上限 120s）；遇 `10015`/`10020` 不阻断，平滑降级 `reference_source = "none"` |
| **AC-06** | US-02,03 / F-04 | 资产本地化与反向同步 | 位图白名单校验、SVG 净化去重；Linux NAS 挂载卷复制无 `PermissionError`；AI 拆分的本地 SVG 自动反向同步，预览零 404 |
| **AC-07** | US-03 / F-05 | 摘要确认与单源互斥 | `READY` 后展示摘要与缺字体提示，人工确认后触发；携带 `mastergo_bundle_id` 时拒绝混传多参考图/Flow 源页/局部拾取 |
| **AC-08** | US-03 / F-06 | Codex 极简直出与护栏 | 默认走 `codex_cli` 冻结契约，支持内置 `view_image` 看图自检；运行过程不执行 `npm install` 或终端 `apply_patch` |
| **AC-09** | US-03,05 / F-06 | 双引擎切换与前端透明 | 在 `.env` 修改 `PROTOFORGE_RUNNER_ENGINE`（`codex_cli` ↔ `cc_cli`）实际生效；`/api/config/runtime` 与 `PromptConfigModal` 只读/可编辑态一致 |
| **AC-10** | US-03 / F-07 | 离线门禁与错误分类 | V1 入库前拦截外链、`.context/`、缺失资产、`≥85%` 整页死图与占位符；`Concurrency limit exceeded` 提示“并发数已达上限”且保留上一版本 |
| **AC-11** | US-04 / F-07 | V1 后脱钩与持续演进 | V1 成功后快照置 `CONSUMED` 且清理 `.context/mastergo/`；断网或清空 Token 后，V2+ 对话编辑、定义模式、Flow 联调、Commit Message、离线导出全通 |
| **AC-12** | US-05 / F-07 | 存量零回归 | 既有 PNG 上传、VLM 拆解、`redesign` 原地重做及切回 `cc_cli` 引擎全流程无退化 |

---

## 四、真实画板实测基准（Debian 环境）

| 用例画板 | 规格 | 预期结果 |
| :--- | :--- | :--- |
| **主屏画板**（`213470401546897` / `1:4728`） | `1920×1200`，20 分区 | 正常编译并生成 V1，逻辑尺寸 `100%` 一致，核心控件偏差 `≤ 3px`、字号偏差 `≤ 1px`，关键文案 `100%`、可见文案 `≥ 98%`，资产 `100%` 可读，核心控件可定义选中 |
| **侧栏画板**（`213470401546897` / `1:5396`） | `506×1086`，9 分区 | 快速完成编译与 V1 生成，离线导出包打开无外链、无 404 |
| **总览大容器反例**（`213470401546897` / `1:2392`） | `14923×7959`，483 分区 | 在 TOC 阶段立即被 `MAX_MASTERGO_SECTIONS = 80` 拦截并提示改选具体单屏画板 |

---

## 五、合并 `main` 放行条件（Merge Gate）

- [ ] `docs/14`、`docs/15` 已删除，`docs/mastergo-integrate/` 4 份文档已提交。
- [ ] DesignSpec 第六节所列 4 项 Code Review 修复（P0/P1/P2）已合入并补充单测。
- [ ] 后端全量 `pytest` 与前端 `npm run build` 全部通过。
- [ ] Debian 实机完成 `1:4728` / `1:5396` 正例与 `1:2392` 拦截反例冒烟，以及 PNG 链路 + V2+ 断网回归。
