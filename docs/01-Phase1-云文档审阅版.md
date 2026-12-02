# 智能交互需求管理平台 — Phase 1（MVP）需求与 User Story 审阅稿

> **版本与状态**：v0.9 冻结版（2026-12-02 · 含 Mentor Pivot：BYOK 锁 Sonnet + Agent 自主图元检索确认，全套 6 份文档统一轨道，待 M0 实测回填后升 v1.0）  
> **配套文档**：[02-详细UserStory](file:///E:/GHK/Code/RequirementPlatform/docs/02-Phase1-详细UserStory.md)（v0.9） / [03-SFS规格](file:///E:/GHK/Code/RequirementPlatform/docs/03-Phase1-SFS软件功能规格说明书.md)（v0.9） / [04-DesignSpec](file:///E:/GHK/Code/RequirementPlatform/docs/04-Phase1-DesignSpec.md)（v0.9） / [05-验收清单](file:///E:/GHK/Code/RequirementPlatform/docs/05-Phase1-验收标准与测试清单.md)（v0.9） / [06-开发排期](file:///E:/GHK/Code/RequirementPlatform/docs/06-Phase1-Milestones与开发排期.md)（v0.9）  
> **周期与人力**：Phase 1（1 周 / 5 个工作日，2 人，首批约 10 名内网种子用户）  
> **文档目的**：用于团队内部对齐与 Mentor 审阅。聚焦“本周做什么、为什么做、做到什么标准”。

---

## 1. 背景与 Phase 1 核心目标

目前手里有一份单文件前端原型（`智能交互需求管理平台 v0.0.5.html`），已经跑通了交互形态，但它只能在个人电脑本地跑、换电脑就丢数据、图元只能手工挑且模型能力不统一，没法在公司内网推广使用。

**Phase 1 的目标很明确**：用 1 周时间，把它从“个人本地原型”升级成公司内网**打开网页就能用、只管说设计（Agent 自主逛图元库弹窗确认）、锁定 Sonnet 保表现、改崩自动回滚的 AI 原型工作台（MVP）**。

| 对比维度 | 现状（本地 HTML 原型） | Phase 1 做完后（内网 Web 服务） |
| :--- | :--- | :--- |
| **使用门槛** | 传本地文件、自己找 API Key 凑合调 | **公司 LDAP 账号直登 + 个人 API Key 自助加密配置（BYOK，平台锁定 Claude Sonnet 保表现）** |
| **数据与资产** | 存本机浏览器，换电脑就丢；图元各自维护 | **NAS 个人空间持久化 + 本地轻量 DB**；**常驻共享图元库（图片+文本描述）全员复用** |
| **输入与生成** | 手工打字、手工挑素材、模型不固定 | **支持文字 + 语音双输入**；**Agent 自主检索图元库并弹出 AskUserQuestion 确认卡片**；后端锁定 **Claude Sonnet**（Claude Code 主引擎，预留 DSH Adapter） |
| **体验与兜底** | 固定小画布缩放；黑盒等待；版本易混 | **默认无感推荐 + 可折叠手动覆盖；消息绑定结果卡片切画布 + 刷新补推**；**只暴露内网可用工具 + 失败不占版本号** |

> **本周明确不做（控住 1 周范围）**：复杂父子需求树、设计规范（Skill）编排、画布点选局部改写、窗口说明固化、正式评审门禁、自动生成开发文档、多分支版本树、跨用户实时协同编辑、用户自选/切换非 Sonnet 模型。

---

## 2. 端到端业务流程与数据隔离（一图看懂）

### Figure 1：用户使用主链路
```mermaid
flowchart LR
    A["LDAP 登录 + BYOK 加密配置 Key"] --> B["进入个人 NAS Workspace\n新建或切换项目"]
    B --> C["输入需求描述（文字 / 语音）\n默认无感：可折叠手动点选覆盖"]
    C --> D1["Phase 1: Agent 经只读 MCP 检索图元库\n（Level 1 文本摘要，省 Token）"]
    D1 --> D2{"找到匹配图元？"}
    D2 -- "有匹配" --> D3["AskUserQuestion 确认卡片\n（awaiting_confirm，立即释放并发槽）"]
    D3 -- "确认并生成" --> D["Phase 2: 按需注入确认图片\n锁定 Sonnet 执行（1 轮上文 : 1 个结果）"]
    D2 -- "无匹配或已手选" --> D
    D --> E{"执行与校验结果"}
    E -- "成功且全内联无外链" --> F["Append-Only 提交 Vn（记 parent_version）\n消息绑定结果卡片，点击可切画布预览与导出"]
    E -- "失败或校验不过" --> G["不占版本号、自动还原基线 Vk\n保留报错与重试入口"]
    F -- "点选 / Focus 任意结果卡片 Vk 继续改" --> C
```

### Figure 2：数据归属与一致性边界
```mermaid
flowchart TD
    subgraph Shared["NAS 共享图元目录 + 本地 DB"]
        Lib["共享图元库（图片 + 文本描述）\n全员可读可建 · 仅创建人可改删\n图片按 SHA-256 存 NAS · 软删除防断链"]
    end

    subgraph UserA["用户 A 的持久化 Workspace"]
        DB["宿主机本地轻量 DB\nuser_settings(Fernet 加密 BYOK) + 项目元数据 + Turn/Vn + seq 事件"]
        WorkDir["宿主机本地 SSD 工作区（/data/work/{uid}/{pid}/）\nindex.html 跑盘 + .context/elements/ 确认后按需快照"]
        NAS["共享 NAS（/mnt/nas/req-platform/workspaces/{uid}/{pid}/）\nversions/vN/ 不可变快照（.tmp+rename 原子写入）"]
    end

    subgraph Engine["服务端 Agent 引擎（锁定 Claude Sonnet，预留 DSH）"]
        MCP["只读图元检索 MCP（elements_mcp）\nel_search_elements / el_propose_elements"]
        Tools["预配置内网白名单工具\n仅开放内网可用安全工具"]
    end

    Lib -- "Phase 1 文本摘要只读发现" --> MCP
    Lib -- "用户确认后 Phase 2 按需拷贝图片+文本" --> WorkDir
    WorkDir <--> Engine
    MCP --> Engine
    Engine -- "校验通过后原子落盘" --> NAS
    DB <--> Engine
    Tools --> Engine
```

---

## 3. Phase 1 精简 User Stories（共 11 条）

按用户从“进门 → 准备素材 → 生成修改 → 预览交付”的自然顺序组织：

| 编号 | 模块 | 用户想要做什么（说人话） | 业务验收（给业务/Mentor 看） | 开发验收（给研发看） |
| :--- | :--- | :--- | :--- | :--- |
| **US-01** | 账号登录 | 用公司 **LDAP 账号**直接登录网页，不用重新注册。 | 输对域账号即进个人工作台，输错有提示；只做登录/登出，不做复杂角色权限。 | 直连公司现有 LDAP 配置鉴权，签发安全会话（Cookie/JWT），未登录全拦截。 |
| **US-02** | 个人空间 | 拥有**持久化的个人空间**，能建多个互不干扰的项目，换电脑或刷新不丢进度。 | 工位做的项目换终端登录能接着改；**AI 运行中禁止删除项目**。 | 本地 SSD `/data/work/` 跑任务 + 共享 NAS（`/mnt/nas/req-platform/...`）存不可变 `versions/vN/` 快照 + 宿主机本地 DB 存元数据；防越权与目录穿越。 |
| **US-03** | 常驻图元库 | 有一个**全员共享的图元库**，沉淀常用控件的说明和示意图，大家互相复用。 | 全员可读可建，仅创建人可改删；预置 6 个只读基础图元；改图元不影响历史 Demo。 | 全局表 + 软删除 + NAS 共享目录 SHA-256 不可变图片存储 + 预留 `version` 字段（对标 Figma 一致性）。 |
| **US-04** | 自主发现与确认 | **默认无感**：只管描述设计，由 Agent **自主检索图元库并通过 `AskUserQuestion` 确认**；保留可折叠手动点选覆盖。 | 不用先翻素材区；Agent 找到合适图元后会弹出内联确认卡片（附缩略图与理由），确认才带入；无匹配直接生成；若手动勾选则自动清空选中态。 | 只读 MCP（`el_search_elements` / `el_propose_elements`）渐进式文本发现；有候选则进 `awaiting_confirm` 释放并发槽，确认后按需快照图片+文本至 `.context/elements/`。 |
| **US-05** | 生成 Demo | 输入需求（可无感推荐或手动点选图元），由后台 **Claude Code（锁定 Sonnet）** 生成**纯离线能点的界面**。 | 只需配一次个人 Key、无需本地装工具；产出的界面无外部 CDN 依赖，自动呈现在画布并记为 `V1`。 | 服务端 `AgentRunner` 无头流式封装（注入用户解密 BYOK Key + 平台锁定 **Claude Sonnet**，预留 DSH Adapter）；Prompt 约束全内联 + 后端外链校验后原子提交 `Vn`。 |
| **US-06** | 版本与血缘 | 每次成功改出新版本 `Vn`，明确记录它基于哪一版（`Vk`），失败绝不占号也不污染旧版。 | 点选/Focus 在任意版本 `Vk` 上发新指令，即自动基于 `Vk` 生成新版本 `Vn`；**失败轮次不占版本号**，保留报错与重试入口且上一版完好。 | Turn 与 `Vn` 分离；Append-Only 单调递增编号 + `parent_version` 溯源；NAS 先写 `.tmp` 再 `rename` 提交，失败自动还原基线 `Vk`。 |
| **US-07** | 客户端体验 | 网页像桌面软件一样顺手，**对话消息直接绑着结果卡片**，点一下就切画布，刷新不丢进度。 | 告别小窗口灰边；点击历史某条消息的结果卡片即可切换并 Focus 左侧画布版本；生成中途或等待图元确认时刷新回来自动续接进展。 | 原生大屏自适应 + 拖拽分栏 + 消息绑定结果卡片；进程内异步执行，事件按 `seq` 持久化（含 `awaiting_confirm`），SSE 支持 `afterSeq` 断线补推。 |
| **US-08** | 预览与导出 | 左侧画布直接点着体验、重置试玩或全屏演示，满意后**一键导出离线发给别人**。 | 画布全部自适应用户当前窗口，支持重置试玩与全屏演示；导出的离线 ZIP 资源包发给同事解压双击 `index.html` 即可自适应体验（含引用图元）。 | 复用原 Demo 安全沙箱 iframe（禁 `allow-same-origin` 防偷 Cookie，自适应用户窗口）；预览态对引用图元做 Base64 临时内联防裂图；离线导出带断网 CSP 的 `index.html` 及引用图元 PNG 资源包（ZIP）。 |
| **US-09** | 内网可控 | **AI 只用内网确定可用的工具**，干活过程实时可见；出错说人话并保留重试入口。 | 看得见 AI 在调用什么、花了多久（告别干等）；失败轮次不占版本号，可一键重试或导出脱敏报错。 | 服务端正向白名单仅暴露内网确定可用且安全工具；4 类标准 Trace 折叠卡片并脱敏；失败保留报错与重试入口。 |
| **US-10** | 语音输入 | 在输入框点击麦克风**直接语音口述**需求或修改意见，自动转文字后微调发送。 | 点击录/停后文字**追加**填入输入框（不自动发送），微调即可提交；无权限或识别失败不影响打字。 | 前端 Web Audio 直出 **16kHz 单声道 WAV**（≤60s/10MB，需内网 HTTPS）→ 后端 `POST /api/asr/transcribe` 调内网 ASR（`paraformer-large-asr-zh`）转写，音频不落盘；严禁公网 Web Speech API。 |
| **US-11** | BYOK 与锁模型 | 用户自助配置**个人 API Key（BYOK）**，平台强锁定 **Claude Sonnet** 保表现、禁切其他模型。 | 登录后右上角配置个人 Key（填一次换终端仍可用，界面只显示掩码、无法改模型）；未配 Key 提交会引导设置。 | 服务端按 LDAP 用户 Fernet 加密存储至 `user_settings`（前端永不回显明文）；平台级锁定 `LOCKED_SONNET_MODEL`（原生支持 Vision，取消纯文本降级逻辑）。 |

---

## 4. 本周功能点拆解与分工速查（WBS）

| 模块 | 编号 | 功能点 | 核心内容 | 归属侧 |
| :--- | :--- | :--- | :--- | :---: |
| **1. 认证与空间** | F1.1 | LDAP 直连登录与会话 | 登录页、直连公司 LDAP 校验、HttpOnly Cookie/JWT 会话拦截。 | 后端 + 前端 |
| | F1.2 | NAS 个人隔离 Workspace | 本地 SSD `/data/work/` 跑盘 + 统一挂载共享 NAS 存版本快照 + 宿主机本地轻量 DB 元数据；多项目 CRUD（项目名 1–80 字符）；防越权与路径穿越；运行中禁删。 | 后端 + 前端 |
| | F1.3 | 单调递增版本与血缘管理 | Turn 与 `Vn` 分离；Append-Only 递增编号 + `parent_version`（基于 `Vk`）溯源；失败不占版本号并自动还原基线。 | 后端 + 前端 |
| **2. 共享图元与发现** | F2.1 | LDAP 共享图元资源库 | 全局表（软删除 + `version` 字段）、NAS 共享目录 SHA-256 不可变图片存储、6 个预置只读图元、新增（图片 + 文本描述）与权限控制。 | 后端 + 前端 |
| | F2.2 | MCP 自主发现与 `AskUserQuestion` 确认 | 只读 MCP（`el_search_elements` / `el_propose_elements`）自主检索 → 内联 `AskUserQuestion` 确认卡片（`awaiting_confirm` 释放并发槽）→ 确认后按需快照至 `.context`；保留可折叠手动覆盖区（发送清空选中态）。 | 前端 + 后端 |
| **3. Agent 引擎** | F3.1 | BYOK 加密托管、锁 Sonnet 与 `AgentRunner` | 无头流式封装（Phase 1 优先 Claude Code，预留 DSH Adapter），按用户解密注入 BYOK Key、平台锁定 **Claude Sonnet** 与可配硬超时，按 `1 轮上文 : 1 个结果` 执行。 | 后端 + 前端 |
| | F3.2 | 纯离线单文件约束与校验 | System Prompt 约束全内联无 CDN；后端校验 HTML 完整性及外链资源标签，通过后原子提交 `Vn`。 | 后端 |
| **4. 客户端体验** | F4.1 | 自适应工作台与结果流绑定 | 原生大屏自适应、拖拽分栏、全屏演示；对话流中每条消息绑定结果卡片，点击可切换画布版本。 | 前端 |
| | F4.2 | 隔离沙箱预览与离线导出 | 复用安全 iframe 沙箱（自适应用户窗口）、重置体验、全屏演示；预览态图元 Base64 临时内联；离线导出含断网 CSP 与引用图元的 ZIP 资源包。 | 前端 + 后端 |
| | F4.3 | SSE 流式推送与断线重连 | 进程内异步执行 + 事件序号 `seq` 持久化 + `afterSeq` 断线补推。 | 后端 + 前端 |
| | F4.4 | 语音输入与内网 ASR 转写 | 前端 Web Audio 直出 16kHz WAV 录音追加回填 + 后端 `POST /api/asr/transcribe` 对接内网 ASR（`paraformer-large-asr-zh`，严禁公网 Web Speech）。 | 后端 + 前端 |
| **5. Trace 与容错** | F5.1 | 内网工具预配置白名单 | 遵循最小权限原则仅暴露内网可用安全工具与只读图元 MCP，**具体可用/可配白名单待 M0 实验实测后固化**。 | 后端 |
| | F5.2 | Tool Trace 展示与失败兜底 | 标准事件脱敏推送与折叠卡片；失败轮次保留报错与重试入口，不污染版本序列。 | 后端 + 前端 |

---

## 5. 供 Mentor 审阅拍板的 3 个关键点

*(注：Phase 1 已按 Mentor 指导对齐 **BYOK 个人加密 Key + 平台锁定 Claude Sonnet** 与 **MCP 自主图元发现 + 两段式 `AskUserQuestion` 确认**；具体可配工具白名单将在 M0 内网 Linux 实验后固化。)*

| 待确认项 | 说明与建议 |
| :--- | :--- |
| **1. 1 周范围与 Pivot 落地匹配度** | 2 人 5 天交付上述 11 条 US / 13 项功能点（砍掉纯文本模型降级，新增 BYOK 与 MCP 自主图元确认），范围是否合适？ |
| **2. M0 内网实测边界** | M0 实测验证 `--mcp-config` 挂载图元 MCP、Claude Code 内网可用/可配工具清单、锁定 Sonnet 真实耗时（定默认硬超时）与全内联 HTML 一次通过率。 |
| **3. 内网 HTTPS 部署域名** | 内网 ASR 已确定（OpenAI 兼容 `/v1/audio/transcriptions`，`paraformer-large-asr-zh`），仅需确认内网 HTTPS 部署域名（浏览器麦克风权限强制要求 HTTPS）。 |
