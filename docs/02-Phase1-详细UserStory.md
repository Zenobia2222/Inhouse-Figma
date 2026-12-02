# 智能交互需求管理平台 — Phase 1（MVP）User Story 与功能点拆解（独立审查版）

> **版本与状态**：v0.9 冻结版（2026-12-02 · 含 Mentor Pivot：BYOK 锁 Sonnet + Agent 自主图元检索确认，全套 6 份文档统一轨道，待 M0 实测回填后升 v1.0）  
> **配套文档**：[01-云文档审阅版](file:///E:/GHK/Code/RequirementPlatform/docs/01-Phase1-云文档审阅版.md)（v0.9） / [03-SFS规格](file:///E:/GHK/Code/RequirementPlatform/docs/03-Phase1-SFS软件功能规格说明书.md)（v0.9） / [04-DesignSpec](file:///E:/GHK/Code/RequirementPlatform/docs/04-Phase1-DesignSpec.md)（v0.9） / [05-验收清单](file:///E:/GHK/Code/RequirementPlatform/docs/05-Phase1-验收标准与测试清单.md)（v0.9） / [06-开发排期](file:///E:/GHK/Code/RequirementPlatform/docs/06-Phase1-Milestones与开发排期.md)（v0.9）  
> **目标周期**：Phase 1（MVP，1 周 / 5 个工作日，2 人并行，首批约 10 名内网种子用户）  
> **背景说明**：基于现有纯前端单文件原型 `智能交互需求管理平台 v0.0.5.html`，将其工程化升级为公司内网可部署的 Web 服务平台，打通「LDAP 登录 + BYOK 加密配置 Key → NAS 个人 Workspace → 共享图元库 → 文字/语音输入驱动 Claude Code（锁定 Sonnet，预留 DSH）经 MCP 自主检索图元并 `AskUserQuestion` 确认后生成与迭代 Demo → 客户端级预览与内网可控 Trace」核心闭环。

---

## 一、Phase 1 目标与范围边界

### 1. 业务价值（Phase 1 完成后带来什么？）
- **自助一次配置、表现稳定可控**：员工用公司 LDAP 登录并在个人中心一次配置自己的 API Key（BYOK 服务端加密，换终端直接复用），平台统一锁定 **Claude Sonnet** 保证生成质量；个人项目与产物持久化在共享 NAS 与本地数据库，刷新页面或换终端无缝续接。
- **无感发现 + 团队级资产复用**：建立全体 LDAP 用户共享的图元资源库（图片 + 文本描述）。用户默认只需口述或输入设计意图，Agent 通过只读 MCP 自主检索图元并在需要时发起 **`AskUserQuestion` 确认卡片**（保留可折叠手动点选覆盖），避免盲目注入或遗漏团队资产。
- **清晰可控的迭代与血缘**：每条对话消息绑定对应结果卡片，点击即可切换画布预览与继续迭代；Turn 与版本 `Vn` 分离，记录 `parent_version` 血缘，失败不占版本号且自动还原基线。
- **过程透明、内网稳定可控**：通过内网工具预配置白名单从源头规避公网工具报错；执行过程（Tool Trace）实时可见；产物事前约束全内联无 CDN + 事后校验，离线打开即用。

### 2. 工程约定
- **架构原则**：直连公司现有 LDAP 协议鉴权；采用**「宿主机本地 SSD `/data/work/` 跑盘 + 统一挂载共享 NAS（`/mnt/nas/req-platform/`）存版本快照与共享图片 + 宿主机本地轻量 DB 存元数据与用户 Fernet 加密 BYOK 密钥」**架构（避免 DB 文件锁冲突与网盘跑盘延迟）；对标 Figma Team Library 机制保障共享图元一致性。
- **引擎与执行模型**：Phase 1 优先封装 **Claude Code** 无头流式执行（**锁定 Claude Sonnet**，按用户注入解密 BYOK Key），预留 DSH Adapter；图元推荐采用 **MCP 渐进式披露（文本索引按需探索）+ 两段式确认状态（`searching` → `awaiting_confirm` 释放并发槽 → `running` 按需拷贝图片+文本）**；采用「`1 轮上文 : 1 个结果`」无状态/显式基线版本（`Vk`）执行模型，进程内异步执行 + SSE 断线补推。
- **安全与隔离**：前端零明文密钥暴露；接口防越权（IDOR）+ UUID 目录防穿越 + 子进程锁定 `cwd`；NAS 写入先写 `.tmp` 再 `rename` 原子提交；预览严格采用隔离 iframe 沙箱（禁止 `allow-same-origin` 与 `allow-scripts` 并存）。

### 3. 明确不在 Phase 1 范围内（Out of Scope）
- 复杂父子需求树管理、Design Skill 多版本编排、窗口说明固化（F1/F2）、画布点选源码级局部改写、正式评审签字门禁、双受众开发文档自动生成、多分支版本树、跨用户实时协同编辑、用户自选/切换非 Sonnet 模型。

---

## 二、Phase 1 核心 User Stories（US-01 ~ US-11）

### 模块 1：身份认证与持久化 Workspace

#### US-01 · LDAP 域账号登录（F1.1）
- **用户故事**：作为需求工程师，我希望用公司 LDAP 域账号直接登录网页平台，以便无需单独注册即可安全访问我的个人空间与团队共享资源。
- **业务验收标准**：
  - 输入正确的公司 LDAP 账号密码即可进入个人工作台；密码错误给出清晰提示；未登录访问受保护页面自动跳转登录页。
  - Phase 1 仅做登录、登出与会话保持，不做复杂多级角色权限体系。
- **开发验收标准**：
  - 后端直连公司现有 LDAP 配置完成鉴权，签发 HttpOnly Cookie / JWT 会话并做全局接口鉴权拦截。

#### US-02 · NAS 个人隔离 Workspace 与多项目管理（F1.2）
- **用户故事**：作为需求工程师，我希望拥有服务端持久化的个人工作空间，能新建、切换、重命名和删除多个项目，以便刷新网页、重启浏览器或换终端后所有进度与历史 Demo 均完整保留。
- **业务验收标准**：
  - 同一用户下不同项目的对话与 Demo 完全隔离；项目名称限制 1–80 字符（禁空名/超长）；换终端登录同一账号可直接续接上次工作。
  - **任务运行期间禁用删除项目按钮**（Phase 1 不做运行中强杀任务）。
- **开发验收标准**：
  - 采用「本地 SSD 跑盘 + 共享 NAS 存快照 + 宿主机本地轻量 DB 存元数据」模型：
    1. 宿主机本地工作区 `/data/work/{ldap_uid}/{project_uuid}/` 供 Agent 低延迟读写；校验通过后的不可变版本快照落共享 NAS（`/mnt/nas/req-platform/workspaces/{ldap_uid}/{project_uuid}/versions/vN/`）；
    2. 对话 Turn 记录、版本血缘与 Tool Trace 事件流存宿主机本地轻量 DB（避免 SQLite 放 NAS 引发锁损坏）；
    3. 项目上下文配置（当前默认展示版本等）。
  - 安全隔离：所有接口强制基于登录态 `owner_ldap` 校验防越权（IDOR）；目录采用服务端 UUID 命名并做 `path.resolve` 前缀校验防目录穿越；拉起 Agent 子进程时锁定 `cwd` 至当前项目本地工作目录。

---

### 模块 2：常驻图元库

#### US-03 · LDAP 共享图元资源库管理（F2.1）
- **用户故事**：作为需求工程师，我希望在一个所有 LDAP 登录用户共享的图元资源库中浏览、搜索、新增和完善常用控件（名称、分类、用途说明、交互行为、示意图），以便团队把高频 UI 资产沉淀下来、互相复用。
- **业务验收标准**：
  - 所有 LDAP 用户均可查看、搜索与新增图元；**仅创建人本人可编辑或删除**自己创建的图元。
  - 系统预置原 Demo 的 6 个基础图元（搜索框、状态筛选、数据表格、详情侧栏、录入表单、状态反馈）作为全员只读种子数据。
  - 编辑或删除共享图元不影响任何人此前已生成的历史 Demo。
- **开发验收标准**：
  - 全局元数据表 `shared_elements(id, name, category, purpose, behavior, image_hash, image_ext, version, creator_ldap, is_deleted, updated_at)` 存宿主机本地 DB。
  - 一致性机制（对标 Figma Team Library）：采用**软删除（`is_deleted`）**防止历史引用断链；图片按 **SHA-256 Hash 不可变落盘至 NAS 共享目录**（`/mnt/nas/req-platform/shared-elements/blobs/{sha256}.{ext}`，PNG/JPG/WebP ≤ 5MB）；预留 `version` 字段供后续协同编辑启用乐观锁。

#### US-04 · Agent 自主检索图元、`AskUserQuestion` 确认与可选手选注入（F2.2）
- **用户故事**：作为需求工程师，我希望能**无感地只描述设计意图**，由 AI 自主逛图元库发现合适控件并在对话流中以 `AskUserQuestion` 卡片询问我是否选用（同时保留可折叠手动点选区做强指定），以便零心智负担地复用团队规范。
- **业务验收标准**：
  - **默认无感推荐**：右侧图元素材区默认处于紧凑/折叠态，用户仅输入设计描述即可发送；若 Agent 检索到匹配图元，会在对话流中弹出内联 **`AskUserQuestion` 确认卡片**（展示推荐图元缩略图、名称、用途与推荐理由，默认勾选，支持取消部分或「确认并生成」/「取消本轮」）；
  - **无匹配自动跳过**：若图元库无相关素材，跳过确认环节直接生成；
  - **可折叠手动覆盖**：用户也可展开素材区手动勾选（单轮最多 12 个），手动指定时跳过 Phase 1 探查直接进入生成，且**发送后自动清空选中态**，本轮消息气泡保留引用记录。
- **开发验收标准**：
  - **MCP 渐进式披露（两段式无阻塞）**：Phase 1（`searching`）向 Agent 挂载只读 stdio MCP（`el_search_elements` 返回轻量文本摘要含 `id/name/category/purpose/behavior/has_image`，零重图片预加载；`el_propose_elements` 输出结构化候选列表）；找到候选后子进程结束并**立即释放全局并发槽位**，Run 状态持久化为 `awaiting_confirm`；
  - **确认态防丢与按需水合（Level 2 Hydration）**：`awaiting_confirm` 卡片经刷新或容器重启仍完整保留；用户点击「确认并生成」触发 Phase 2（`POST /api/runs/{run_id}/confirm-elements`），后端仅将用户确认的图元**图片 + 文字说明不可变快照拷贝**至本轮 `.context/elements/` 后进入 `running` 阶段喂给 Agent。

---

### 模块 3：AI 引擎驱动生成与版本血缘管理

#### US-05 · BYOK 注入、锁定 Sonnet 与纯离线约束校验（F3.1, F3.2）
- **用户故事**：作为需求工程师，我希望提交需求描述（结合自主确认或手选的图元）后，由后台 **Claude Code（平台锁定 Claude Sonnet）** 使用我的个人 API Key 生成纯离线可点击操作的交互界面，以便无需配置本地 CLI 工具即可获得稳定高质量原型。
- **业务验收标准**：
  - 产出的 Demo 必须是**全内联、无外部 CDN 依赖的纯离线单文件交互界面**，生成校验通过后自动在画布展示并记为新版本 `Vn`；生成效果由平台统一锁定的 **Claude Sonnet** 模型兜底保障。
- **开发验收标准**：
  - 服务端封装统一 `AgentRunner` 无头流式调用（**Phase 1 优先 Claude Code，预留 DSH Adapter**），服务端解密当前用户的 BYOK API Key 并安全注入内网网关子进程环境，**强制锁定模型为 `LOCKED_SONNET_MODEL`**，按 **`1 轮上文 : 1 个结果`** 执行（显式传入本轮基线 `Vk` + 指令 + `.context/elements/`，HTML 内图元统一引用 `./assets/{sha256}.{ext}`）。
  - **事前约束 + 事后校验**：System Prompt 明确约束全内联无 CDN；后端校验 `/data/work/.../index.html` 完整性及是否含外链资源标签（`<script src="http...">` / `<link href="http...">`），校验通过后通过同目录 `.tmp` + `rename` 原子提交至 NAS `versions/v{N}/index.html`。

#### US-06 · 单调递增版本与血缘管理（F1.3）
- **用户故事**：作为需求工程师，我希望每次成功修改都生成单调递增的独立版本（`V1 / V2 / V3…`）并记录它基于哪一版改出，且失败轮次不占用版本号、不污染已有好用的版本。
- **业务验收标准**：
  - Turn（对话轮次）与 `Vn`（有效产物版本）分离；点选/Focus 在任意版本 `Vk` 上发新指令，即自动基于 `Vk` 的结果生成新版本 `Vn`（线性版本序列，不做复杂分支）。
  - **失败的轮次不占版本号**，工作区自动还原为基线 `Vk`，上一版好用的 Demo 始终完好无损。
- **开发验收标准**：
  - 版本表采用 **Append-Only 单调递增编号**，并记录 **`parent_version`**（标识本版基于 `Vk` 改出，首版为 `0`）；
  - 失败或校验不通过时，`runs.result_version` 保持 `NULL`，立即用 NAS `versions/v{base_version}/index.html` 还原本地工作区 `/data/work/.../index.html`（若无基线则清理半成品）。

---

### 模块 4：客户端级体验、沙箱预览与内网可控 Trace

#### US-07 · 自适应工作台、结果流绑定与 SSE 断线重连（F4.1, F4.3）
- **用户故事**：作为需求工程师，我希望网页像桌面软件一样顺手（大屏自适应、可拖分栏），对话流里每条消息直接绑定对应结果卡片，点一下就能切换并 Focus 画布版本；生成中途或等待图元确认时刷新网页也不丢进度。
- **业务验收标准**：
  - 告别固定缩放外壳；在对话流中点击任意消息绑定的结果卡片（如 `V2 · 基于 V1`），左侧画布即时切换并 Focus 到该版本，直接发送新指令即基于该版生成新版本。
  - 任务运行中或处于 `awaiting_confirm` 等待确认状态时，刷新页面或容器重启后均可自动续接进度与交互卡片。
- **开发验收标准**：
  - 原生响应式双栏 + 拖拽分栏 + 专注全屏；对话消息卡片直接关联 `result_version` 与 `parent_version`；
  - 后端采用**进程内异步执行** + 事件序号 `seq` 持久化至本地 DB（`awaiting_confirm` 落库 `proposed_elements_json`），前端通过 SSE `GET /api/runs/{run_id}/stream?afterSeq=N` 实现断线重连与增量补推。

#### US-08 · 隔离沙箱实时预览与离线资源包导出（F4.2）
- **用户故事**：作为需求工程师，我希望在左侧画布直接点击体验 Demo（自适应当前窗口大小），支持重置试玩状态与全屏演示，并一键导出离线资源包（含引用的图元图片）发给他人离线打开。
- **业务验收标准**：
  - 左侧沙箱画布全量自适应用户当前预览窗口，支持重置试玩与全屏演示；
  - 导出的离线 ZIP 资源包无需登录平台，同事解压后双击 `index.html` 即可自适应窗口完整离线体验（引用的图元图片不裂图）。
- **开发验收标准**：
  - 复用原 Demo `PreviewRuntime` 成熟的隔离沙箱内核：iframe 严格配置 `sandbox="allow-scripts allow-forms"`（**严禁**开启 `allow-same-origin`），宽高 `100%` 自适应用户窗口；
  - **预览态防裂图**：因沙箱禁止 `allow-same-origin` 会导致请求 `/api/elements/blobs/...` 无 Cookie 返回 401，服务端返回预览 HTML 时对引用的图元做 **Base64 临时内联**（NAS 源文件保持干净）；
  - **离线 ZIP 导出**：打包带断网 CSP 的 `index.html`（图片路径重写为相对路径 `./assets/...`，自适应浏览器窗口）与被引用的图元图片资源包（ZIP）。

#### US-09 · 内网工具预配置白名单、Trace 可视化与失败兜底（F5.1, F5.2）
- **用户故事**：作为需求工程师，我希望 AI 只调用公司内网确定可用的工具，执行期间能实时看到它调用了哪些工具、状态与耗时；万一出现异常或超时，失败轮次保留报错与重试入口且不污染版本序列。
- **业务验收标准**：
  - 消除“黑盒转圈”；从源头避免因调用公网不可达工具导致的频繁报错；失败轮次保留在对话流中，展示可读错误原因与「重试本轮」「导出脱敏报错」入口，不占版本号、不毁已有 Demo。
- **开发验收标准**：
  - **正向最小权限白名单**：服务端提前配置并**仅向 Agent 暴露内网确定可用且安全的工具**（如项目目录内文件读写及只读图元 MCP），未配置工具不可见；
  - **标准化 Trace**：解析 Agent 输出流为统一标准卡片（`thinking` / `read` / `edit` / `validate` 与确认卡片 `ask_user`，加终态 `error` / `done`），自动脱敏（隐藏 BYOK 密钥与宿主机/NAS 真实绝对路径）后以折叠卡片实时展示；
  - **失败兜底**：异常时记录 `runs.error_code/error_message_safe`，还原本地工作区基线并开放原轮次一键重试。

#### US-10 · 语音输入需求与修改意见（F4.4）
- **用户故事**：作为需求工程师，我希望在对话输入框点击麦克风直接语音口述需求或修改意见，自动转为文字追加填入输入框并允许微调，以便在快速构思或评审现场更高效地表达想法。
- **业务验收标准**：
  - 点击开始/停止录音后，识别文字**追加**填入当前输入框，人工确认与微调后再点发送（不自动发送，避免误识别触发无效生成）；
  - 麦克风无权限或语音识别失败时给出友好提示，不影响正常手动打字输入。
- **开发验收标准**：
  - 前端通过 Web Audio API 直接录制并编码为 **16kHz 单声道 PCM16 WAV**（单次 ≤ 60 秒、≤ 10 MB，零 `ffmpeg` 依赖），展示录音时长与转写状态；网页需部署在内网 HTTPS（或 `localhost`）以启用浏览器麦克风权限；
  - 后端提供 `POST /api/asr/transcribe`（需 LDAP 鉴权，`multipart/form-data`），直接透传至公司内网 OpenAI 兼容 ASR 接口（默认 `paraformer-large-asr-zh`，**严禁使用依赖公网的浏览器原生 Web Speech API**）；返回 `{ text }`，临时音频转写后即刻销毁不落盘。

#### US-11 · 个人 API Key 自助配置（BYOK）与 Sonnet 模型锁定（F3.1）
- **用户故事**：作为需求工程师，我希望在网页右上角一次配置并保存自己的个人 API Key（换电脑登录也能自动带出），且平台默认并锁定使用 Claude Sonnet 模型，以便既解决额度与账单归属又不必纠结模型选择或踩到劣质模型坑。
- **业务验收标准**：
  - 登录后右上角明确展示「API Key 状态」（未配置 / 掩码预览如 `sk-****1234`）与只读的「当前锁定模型：Claude Sonnet」徽标，界面**不提供任何模型切换入口**；
  - 配置一次个人 Key 后换终端或刷新无需重填；浏览器端永不显示完整明文 Key；未配置个人 Key 提交生成时给出明确引导提示并弹出配置框。
- **开发验收标准**：
  - 宿主机本地 DB 新增用户级 `user_settings(user_ldap PK, api_key_encrypted, api_key_masked, updated_at)`，服务端使用 `KEY_ENCRYPTION_SECRET` 做 Fernet 对称加密存库；`GET /api/user/api-key` 仅返回 `{ configured, masked_key, locked_model }`，严禁跨用户访问；
  - 模型由平台全局锁定为 `LOCKED_SONNET_MODEL`（原生支持 Vision，不再支持纯文本降级）；未配置个人 Key 调用 `POST /api/projects/{id}/runs` 直接拦截返回 `400 API_KEY_REQUIRED`。

---

## 三、Phase 1 功能点拆解速查表（WBS）

| 模块 | 编号 | 功能点 | 核心内容 | 归属侧 |
| :--- | :--- | :--- | :--- | :---: |
| **1. 认证与空间** | F1.1 | LDAP 直连登录与会话 | 登录页、直连公司 LDAP 校验、HttpOnly Cookie/JWT 会话拦截。 | 后端 + 前端 |
| | F1.2 | NAS 个人隔离 Workspace | 本地 SSD `/data/work/` 跑盘 + 统一挂载共享 NAS 存版本快照 + 宿主机本地轻量 DB 元数据；多项目 CRUD（项目名 1–80 字符）；防越权与路径穿越；运行中禁删。 | 后端 + 前端 |
| | F1.3 | 单调递增版本与血缘管理 | Turn 与 `Vn` 分离；Append-Only 递增编号 + `parent_version`（基于 `Vk`）溯源；失败不占版本号并自动还原基线。 | 后端 + 前端 |
| **2. 共享图元与发现** | F2.1 | LDAP 共享图元资源库 | 全局表（软删除 + `version` 字段）、NAS 共享目录 SHA-256 不可变图片存储、6 个预置只读图元、新增（图片 + 文本描述）与权限控制。 | 后端 + 前端 |
| | F2.2 | MCP 自主发现与 `AskUserQuestion` 确认 | 只读 MCP（`el_search_elements` / `el_propose_elements`）自主检索 → 内联 `AskUserQuestion` 确认卡片（`awaiting_confirm` 释放并发槽）→ 确认后按需快照（图片 + 文本）至 `.context`；保留可折叠手动区（发送清空选中态）。 | 前端 + 后端 |
| **3. Agent 引擎** | F3.1 | BYOK 加密托管、锁 Sonnet 与 `AgentRunner` | 无头流式封装（Phase 1 优先 Claude Code，预留 DSH Adapter），按用户解密注入 BYOK Key、平台锁定 **Claude Sonnet** 与可配硬超时，按 `1 轮上文 : 1 个结果` 执行。 | 后端 + 前端 |
| | F3.2 | 纯离线单文件约束与校验 | System Prompt 约束全内联无 CDN；后端校验 HTML 完整性及外链资源标签，通过后原子提交 `Vn`。 | 后端 |
| **4. 客户端体验** | F4.1 | 自适应工作台与结果流绑定 | 原生大屏自适应、拖拽分栏、全屏演示；对话流中每条消息绑定结果卡片，点击可切换画布版本。 | 前端 |
| | F4.2 | 隔离沙箱预览与离线导出 | 复用安全 iframe 沙箱（自适应用户窗口）、重置体验、全屏演示；预览态图元 Base64 临时内联；离线导出含断网 CSP 与引用图元的 ZIP 资源包。 | 前端 + 后端 |
| | F4.3 | SSE 流式推送与断线重连 | 进程内异步执行 + 事件序号 `seq` 持久化 + `afterSeq` 断线补推（含 `awaiting_confirm`）。 | 后端 + 前端 |
| | F4.4 | 语音输入与内网 ASR 转写 | 前端 Web Audio 直出 16kHz WAV 录音追加回填 + 后端 `POST /api/asr/transcribe` 对接内网 ASR（`paraformer-large-asr-zh`，严禁公网 Web Speech）。 | 后端 + 前端 |
| **5. Trace 与容错** | F5.1 | 内网工具预配置白名单 | 遵循最小权限原则仅暴露内网可用安全工具与只读图元 MCP，**具体可用/可配白名单待 M0 实验实测后固化**。 | 后端 |
| | F5.2 | Tool Trace 展示与失败兜底 | 标准事件脱敏推送与折叠卡片；失败轮次保留报错与重试入口，不污染版本序列。 | 后端 + 前端 |

---

## 四、供独立审查人重点确认的 3 个问题

*(注：Phase 1 已按 Mentor 指导对齐 **BYOK 个人加密 Key + 平台锁定 Claude Sonnet** 与 **MCP 自主图元发现 + 两段式 `AskUserQuestion` 确认**；具体可配工具白名单将在 M0 实验后固化。)*

1. **范围与周期匹配度**：上述 11 条 US（13 个功能点，砍掉纯文本降级，新增 BYOK 与 MCP 两段式自主推荐确认）由 2 人在 1 周（5 个工作日）内交付，范围是否合理？
2. **M0 实验与实测边界**：需在 M0 内网 Linux 实测确认 Claude Code 挂载 `--mcp-config` 的稳定性、可用工具白名单、锁定 Sonnet 的真实生成耗时（定默认硬超时）、流式事件粒度及全内联 HTML 一次通过率。
3. **内网 HTTPS 部署域名确认**：内网 ASR 已确定（OpenAI 兼容 `/v1/audio/transcriptions`，`paraformer-large-asr-zh`），仅需确认前端访问具备内网 HTTPS 域名（浏览器麦克风权限强制要求 HTTPS）。
