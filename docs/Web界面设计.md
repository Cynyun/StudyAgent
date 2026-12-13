# StudyAgent Web 界面设计

> 版本：v1.2 · 2026-12-10 · 状态：**已实现（M141–M146；`app/web/`）**
> 读者：接手实现 Web 界面的 Agent（以下简称“实现方”）
> 关联文档：[需求分析.md](需求分析.md)、[系统设计.md](系统设计.md)、[RAG方案.md](RAG方案.md)、[README.md](../README.md)
> 交付边界：本文件只定义 **Web 界面、HTTP 接口、会话编排与验收标准**，不提供实现代码。实现方按本文件落代码，不改动 10 个工具的契约与确认闸门的安全语义。

---

## 0. 一句话目标

在浏览器里完成“**自然语言提问 → 模型调用真实工具 → 展示执行过程 → 展示学习计划 → 用户明确确认 → 逐条写入待办**”的完整闭环，并让用户随时看得见 Agent 正在做什么。

界面不是第二个业务后端：**所有作业/任务的查询与增删改、计划生成、资料检索，仍然只经过现有的 10 个工具**。Web 层只负责会话、展示、确认动作的转发。

---

## 1. 目标与非目标

### 1.1 目标

| 编号 | 目标 | 可验证结果 |
| --- | --- | --- |
| G1 | 浏览器完成 F01–F06、F09 | 查作业、查待办、排计划、确认、创建、拒绝、异常提示均可只用鼠标完成 |
| G2 | 确认与具体计划绑定 | 确认按钮携带 plan_id；计划变化、过期、已消费时后端拒绝写入 |
| G3 | 执行过程可见 | 模型思考、当前工具、成功/失败、耗时在界面上实时可见 |
| G4 | 刷新不丢会话 | 同一标签页刷新后恢复消息、计划卡片与待确认状态 |
| G5 | 不绕过 Agent | Web 层没有 create_task 的直连入口；写入只能由 Agent 在确认后调用工具 |
| G6 | 可交接、可测试 | 接口有稳定 DTO；离线模式可复现全部 UI 流程；有 API 自动化测试 |
| G7 | 附件输入 | 文本/PDF/DOCX 全文与图片可上传；超过 1000 字逐附件确认；图片能力不支持时明确提示且不发送；附件条不改变输入栏宽度 | 上传/确认/发送/预览/删除均可用；输入栏与消息区左右边界一致 |

### 1.2 非目标（v1 明确不做）

- 多用户注册、登录、权限体系；本项目是本机单用户学习助理。
- 云端部署、HTTPS 证书、反向代理配置。
- Token 级流式输出（逐字打字机）；v1 只做“阶段级”状态提示，见 6.3。
- 在网页里编辑计划条目、勾选部分条目、拖拽改期；计划只能整体确认、拒绝或让 Agent 重新生成。
- 资料入库管理后台；附件只作为当前对话上下文，不自动加入 RAG 索引。
- 直接展示原始日志文件、工具入参 JSON、系统提示词或 API Key。

> 如果后续要做逐条编辑或 SSE 流式输出，按第 13 节的扩展点单独排期，不要塞进 v1。

---

## 2. 用户与场景

### 2.1 用户

| 角色 | 关注点 | 界面要满足 |
| --- | --- | --- |
| 学生（主用户） | 我有哪些作业、什么时候截止、帮我排计划、确认后加到待办 | 低认知负担；计划可核对；写入前有明确确认 |
| 课程评估者/教师 | 工具是否真的被调用、有没有编造、未确认是否写入 | 执行轨迹可见；计划与任务 ID 可核对；错误不被伪装成成功 |
| 实现/维护者 | 接口是否稳定、离线能否复现 | DTO 明确；离线模式；测试命令固定 |

### 2.2 关键场景

| 场景 | 用户动作 | 期望界面 | 对应需求 |
| --- | --- | --- | --- |
| S1 查询作业 | 输入“我下周有哪些作业” | 助手回答 + 工具 get_assignments 成功记录 + 截止日期 | F01/F02/F08 |
| S2 查询待办 | 输入“我还有哪些没做” | 助手回答 + get_tasks 记录 + 完成状态 | F03/F08 |
| S3 生成计划 | 输入“每天 2 小时，帮我排计划” | 计划卡片：逐条日期/课程/估时/截止/来源；不写库 | F04/F06 |
| S4 明确确认 | 点“确认并创建”并在弹窗勾选确认 | 逐条写入；显示任务 ID；审计来源 ui | F05/F09 |
| S5 含糊回应 | 输入“好的/可以” | 不出现“已创建”；助手追问“需要我按这份计划创建吗？” | F09 |
| S6 拒绝/修改 | 点“暂不创建”或说“改成周六不排” | 旧计划标记 REJECTED/SUPERSEDED；不写库 | F09 |
| S7 工具失败 | 数据库/模型异常 | 显示失败工具与错误码；助手不谎报成功 | F09 |
| S8 刷新恢复 | F5 | 消息、计划卡片、待确认按钮恢复 | F07 |
| S9 上传附件 | 选择 PDF/图片，输入“总结这份资料” | 附件 chip/缩略图；超过 1000 字逐项确认；发送后消息保留附件；图片能力不支持时提示且不发送 | F11 |

---

## 3. 信息架构与页面布局

### 3.1 桌面布局（≥ 1280 px）

三栏，最大内容宽度 1440 px，页面本身不出现横向滚动：

~~~text
┌────────────────────┬──────────────────────────────────┬──────────────────────┐
│ 左栏 240px         │ 主聊天区 fluid                   │ 右栏 360px           │
│                    │                                  │                      │
│ StudyAgent         │ 顶栏：今天 · 模型下拉 · 离线徽标  │ 本次会话             │
│ 学习助理           │                                  │  · 已创建 N 条       │
│                    │ 消息列表                         │  · 待确认计划        │
│ [+ 新对话]         │  · 用户气泡                      │  · 当前阶段          │
│                    │  · 助手气泡                      │                      │
│ 会话摘要           │  · 计划卡片                      │ 可用工具（点击填入） │
│  · 已创建 / 待确认 │  · 执行过程（可折叠）            │  · 查询作业          │
│ 最近对话           │                                  │  · 查询待办          │
│  · 只读历史（SQLite）                                 │  · 制定学习计划      │
│ 最近创建           │ 输入区                           │  · 创建待办（可写）  │
│  · 最近 5 条待办   │  [textarea]              [发送]  │  · 检索课程资料      │
│ 学习概览           │  Enter 发送 · Shift+Enter 换行   │                      │
│  · 待办/完成/作业  │                                  │                      │
│ 安全说明           │                                  │                      │
└────────────────────┴──────────────────────────────────┴──────────────────────┘
~~~

- 左栏：品牌、新对话、本次会话摘要、最近对话（SQLite 持久化，只读）、最近创建、学习概览、安全说明；不放大段帮助文本。
- 主区：唯一的主任务区；消息按时间正序，最新消息自动滚到底部，但用户向上滚动时不要强制拉回。
- 右栏：上下文面板。桌面显示；窄屏（< 1280 px）与左栏一起折叠为顶栏按钮打开的抽屉。工具卡片文案来自 `static/data/tools.json`，点击只把示例提示词填入输入框，不自动发送、不直接执行。

### 3.2 抽屉模式（< 1280 px）

- 顶栏：菜单按钮、标题、状态徽标；左右栏同时改为抽屉。
- 消息区全宽；计划卡片改为纵向卡片列表，不出现横向表格滚动。
- 输入区固定在底部，考虑 env(safe-area-inset-bottom)；键盘弹起时不遮挡输入框。
- 确认弹窗改为底部 Sheet（仍保留 role=dialog 与焦点陷阱），最大高度 85vh，内容可滚动。

### 3.3 响应式断点

| 断点 | 布局 | 计划展示 | 左右栏 |
| --- | --- | --- | --- |
| ≥ 1280 | 三栏 | 表格 | 常驻 |
| 900–1279 | 单栏 | 表格/紧凑表格 | 两侧同时抽屉 |
| 600–899 | 单栏 | 卡片 | 两侧同时抽屉 |
| < 600 | 单栏 | 卡片 | 两侧同时抽屉；按钮全宽 |

### 3.4 组件清单

| 组件 | 职责 | 关键约束 |
| --- | --- | --- |
| AppShell | 三栏骨架、抽屉、Toast 容器 | 不承载业务状态 |
| Sidebar | 品牌、新对话、会话摘要、最近对话、最近创建、学习概览、安全说明 | 历史只读；新建/重置需要确认 |
| HistoryList | 最近对话与最近创建，点击历史打开只读详情 | 只 GET 历史，不提供恢复/写入入口 |
| HistoryDialog | 历史消息、计划快照、工具时间线 | 只读；计划操作按钮隐藏；不恢复旧会话 |
| ToolList | 10 个工具卡片、说明与示例提示词 | 文案来自 tools.json；点击只填入输入框；写工具显示“可写” |
| PendingChangeBar | 输入栏上方的变更批次确认条 | 单项更新“确认修改”、单项创建“确认创建”、多项“确认执行 N 项”、含删除固定“确认删除”；列出整批 summary |
| OverviewDialog | 学习概览的只读列表 | 待办/已完成/作业；不提供编辑或写入入口 |
| ChatHeader | 日期、模型选择器（自定义下拉面板）、离线徽标、连接状态 | 只显示模型 ID；不显示 API Key/Base URL；下拉面板与外观菜单同风格，单个模型也可展开 |
| MessageList | 消息、计划卡、空状态、滚动锚点 | 新消息 aria-live=polite |
| MessageBubble | 用户/助手/系统消息 | 用户内容只走 textContent；助手内容走安全 Markdown 子集 |
| PlanCard | 结构化计划、状态、确认/拒绝/调整入口 | 只对 PENDING 显示确认按钮 |
| ConfirmDialog | 二次确认、条目摘要、勾选、提交 | 默认未勾选；焦点陷阱；ESC 取消 |
| ToolTimeline | 模型等待、工具开始/结束、耗时、错误 | 不显示参数与原始 JSON |
| Composer | 多行输入、字数、发送、快捷键 | 忙碌时禁用；失败保留草稿 |
| StatusBar | 当前阶段、当前工具、已等待秒数 | 轮询更新，不打断阅读 |
| Toast | 成功/失败/网络提示 | 不使用 alert() |
| EmptyState | 首次进入的问候与示例问题 | 示例只填入输入框，不自动发送 |

---

## 4. 视觉与文案规范

### 4.1 视觉方向

“安静的纸质学习工具”，不是聊天玩具：低饱和、清晰层级、足够留白；重点靠字重和边框，不靠大面积高饱和色。

| Token | 建议值 | 用途 |
| --- | --- | --- |
| --bg | #f7f5f0 | 页面底色（暖白） |
| --surface | #ffffff | 卡片/输入区 |
| --ink | #1f2933 | 主文字 |
| --muted | #667085 | 次要文字 |
| --line | #e4e0d8 | 分隔线/边框 |
| --accent | #2f6f5e | 主按钮、焦点环（墨绿） |
| --accent-weak | #e7f0ec | 选中/提示底色 |
| --warn | #b26a00 | 待确认、慢响应提示 |
| --danger | #b42318 | 失败、过期 |
| --ok | #2e7d4f | 成功、已写入 |
| 圆角 | 10px 卡片 / 8px 按钮 / 999px 徽标 | 统一 |
| 阴影 | 0 1px 2px rgba(16,24,40,.06) | 仅浮层/弹窗 |

- 字体：system-ui, -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif；正文 15–16px，行高 1.65；不加载外部字体。
- 支持 prefers-color-scheme: dark：深色底 #14181c、卡片 #1c2329、文字 #e6e8eb；对比度仍满足 4.5:1。
- 动效只用于状态出现/折叠，时长 120–180ms；prefers-reduced-motion 时关闭。

### 4.2 文案基调

- 说人话，不用“正在执行工具调用链”这类实现术语；工具名可以保留英文（与日志一致）。
- 不承诺结果：等待时说“正在处理”，完成后再报“已创建/未创建”。
- 失败时先给结论，再给下一步；不要只抛错误码。
- 关键文案见附录 A，实现方应直接复用，避免同一状态多种说法。

---

## 5. 交互流程

### 5.1 首次进入

1. 读取 sessionStorage.studyagent_session_id；有则 GET /api/sessions/{id}。
2. 404/失效：POST /api/sessions 新建，写回 sessionStorage。
3. 拉取 GET /api/health 与 GET /api/tools；渲染模型下拉框、离线徽标、工具列表。模型列表由 GET /api/models 异步加载，不阻塞首屏；下拉切换调用 POST /api/sessions/{sid}/model。即使只返回一个模型，下拉仍可展开查看，仅在会话未就绪或正在执行一轮时禁用。
4. 无消息时显示问候、3 个示例问题、隐私说明“数据只保存在本机 SQLite；创建待办前一定会先请你确认”。
5. 焦点放在输入框；不自动发请求、不自动滚动动画。

### 5.2 发送一条消息

1. 前端校验：非空、≤ 2000 字；忙碌/离线服务不可用时禁止发送。
2. 乐观插入用户气泡；清空输入框但保留草稿副本；禁用发送。
3. POST /api/sessions/{id}/messages，请求体 {"text": "..."}；同时启动状态轮询（500ms）。
4. 轮询 GET /api/sessions/{id}/state：
   - phase=thinking → 状态条“正在思考…” + 已等待秒数；
   - phase=tool → 状态条“正在调用 get_assignments…”；
   - 超过 20 秒追加“本地模型较慢，仍在处理”，不要重复弹窗。
5. 响应返回后停止轮询；渲染助手气泡、工具时间线；若有 plan 则插入计划卡片。
6. 滚动到新内容；焦点回到输入框；若失败，保留用户原文并提供“重试/刷新会话”二选一。

> 为什么用轮询而不是 SSE：现有 AgentLoop 是同步、非流式，工具调用是阶段性的；轮询 500ms 已能覆盖“模型等待/工具执行”，实现复杂度远低于在同步循环上搭事件总线。v1 不引入 WebSocket。

### 5.3 生成计划

1. 助手调用 draft_study_plan；响应中的 plan 为 PENDING。
2. 计划卡片展示：
   - 摘要：共 N 条 · 每天最多 120 分钟 · 覆盖 7 天；
   - 表格/卡片：序号、日期、待办标题、课程、预计分钟、优先级、截止日、来源；
   - “排除了什么/假设了什么”折叠区（assumptions、excluded）；
   - 底部：确认并创建 主按钮、调整计划 次按钮、暂不创建 文字按钮。
3. 计划卡片必须显示 plan_id 的短码（如 plan-d7e1…）与过期时间（倒计时），用于用户核对与排障；不显示 plan_hash 全文。
4. 没有条目（plan_id=null）时不显示确认按钮，只显示“窗口内没有需要新建的待办”与假设说明。

### 5.4 确认并创建（安全关键）

1. 点击“确认并创建”打开 ConfirmDialog：
   - 标题“确认创建 N 条待办？”；
   - 列出每条的日期、标题、课程、截止日；
   - 说明“确认后会写入本机待办库，并记录本次确认来源”；
   - 复选框“我已核对以上 N 条待办”，默认未勾选；
   - 主按钮在勾选前 disabled；取消/ESC 关闭且不发请求。
2. 勾选后点击“确认并创建”：
   - 立即禁用弹窗按钮，显示“正在按计划逐条创建…”；
   - POST /api/sessions/{id}/plans/{plan_id}/confirm，body 可带 plan_hash 做二次校验；
   - 状态轮询显示 confirming/tool。
3. 成功：
   - 关闭弹窗；计划卡状态变为 CONSUMED（全部成功）或 PARTIAL（部分失败）；
   - 显示结果条“已创建 N 条： #5 习题册 3.1–3.4、#6 …”；失败项单独列出错误码；
   - 助手回复中的“已创建”必须与本轮真实写入一致（后端已有 E_CLAIM_UNVERIFIED 兜底）。
4. 失败：
   - 409 E_EXPIRED：计划过期，卡片显示“已过期，请让助理重新生成”，隐藏确认按钮；
   - 409 E_PLAN_MISMATCH：计划已变化，刷新计划卡片，提示“计划已更新，请重新核对”；
   - 409 E_BUSY：上一轮还在执行，提示稍候，不重复提交；
   - E_DB/E_NOT_APPROVED：显示失败原因，不假装成功；保留计划卡供核对。
5. **禁止**：前端直接调用 create_task、直接拼 SQL、或在没有 plan_id 的情况下提供“一键创建”。

### 5.5 含糊回应、拒绝、修改

- 用户在计划待确认时说“好的/可以/按你的来”：后端 classify 判 AMBIGUOUS，不签发凭证；界面只显示助手追问，**不得**自动把含糊话当成确认，也不得自动弹确认框。
- 点“暂不创建”：POST /plans/{id}/reject，计划变 REJECTED；卡片收起按钮，保留记录。
- 点“调整计划”：不直接拒绝；把输入框预填为“请调整计划：”，聚焦输入框。用户发送后，后端按 MODIFY 将旧计划标 SUPERSEDED，新计划重新生成。
- 计划已被新计划替代：旧卡片显示 SUPERSEDED，按钮全部禁用，避免对旧计划确认。

### 5.6 刷新、恢复与新对话

- 刷新：sessionStorage 保留会话 ID；GET /sessions/{id} 返回内存中的消息与当前计划，恢复滚动位置（可选）。
- 服务重启：会话不存在 → 自动新建，Toast“之前的会话已结束，已新建会话”；不伪造旧消息。
- “新对话”：弹确认“将清空当前对话上下文，不会删除已创建的待办”；确认后 POST /reset；后端拒绝当前 PENDING 计划、把旧会话快照写入 `web_sessions`，关闭旧会话并新建一个空会话，返回新 `session_id`；前端写入 sessionStorage 并整体替换视图。数据库任务不变。
- 历史：每次轮次结束、拒绝计划、重置/关闭会话时 upsert 快照（title/preview/message_count/created_tasks/transcript_json）；左栏只展示**除当前会话外**的历史，点击只读详情；历史不提供恢复、确认或写入入口。
- 关闭标签页不删除会话；服务端 2 小时无活动后回收，回收前持久化历史并关闭 DB 连接。

### 5.7 异常与慢响应

| 情况 | 界面 | 行为 |
| --- | --- | --- |
| 网络断开 | 顶部红色横幅“无法连接本地服务” | 禁用发送；提供“重试连接”；不自动重发写入 |
| 模型 30s 无响应 | 状态条秒数继续增长；20s 后加“本地模型较慢” | 不弹窗；允许继续等待 |
| 模型返回 E_MODEL | 助手气泡显示“模型服务暂时不可用，我没有执行任何操作” | 保留输入；提供“重试” |
| 工具失败 | 时间线红色行 + 错误码；助手转述 | 不显示“成功”；不自动重试写入 |
| 请求 409 E_BUSY | Toast“上一轮还在处理，请稍候” | 保留草稿；继续轮询 |
| 会话 404 | Toast“会话已过期，已新建” | 新建会话；不恢复旧消息 |
| 部分写入 | 计划卡 PARTIAL；成功/失败分组 | 提示“可让助理补写剩余条目”，不自动重试 |

### 5.8 单条/批量任务与作业变更（pending change）

计划创建之外的更新/新建/软删除，不弹 ConfirmDialog，而是使用输入栏上方的待确认条：

1. 用户说“把任务 #4 优先级改成高，把任务 #3 标记完成”时，Agent 可在一轮内调用多个写工具；未确认的写工具返回 E_NOT_APPROVED，后端把本轮所有写指令收集成 pending 批次（按 name+args 去重，共享 5 分钟 TTL），不是只保留第一条；
2. 前端从 view.pending_change 读取 summary/count/actions/requires_phrase，在输入栏上方显示完整条目列表：
   - 一项更新：确认修改；
   - 一项新建：确认创建；
   - 多项：确认执行 N 项；
   - 任一项删除：固定“确认删除”，整批都必须用这个短语；
   - 右侧“取消”发送“取消”，不执行；
3. 点击按钮等价于发送对应文本，仍走 POST /messages 与 AgentLoop._handle_confirmation，不新增写库 API；
4. 后端签发一次性 ApprovalHandle，先补 assistant.tool_calls，再按顺序执行整批，并把每条 tool 结果回灌模型；删除类要求“确认删除”，普通“确认/好的”不会执行；
5. 部分条目失败不影响后续条目；时间线逐条显示成功/失败，总结必须列出失败项，不得谎报。成功后 view.pending_change 消失。

### 5.9 学习概览与布局拖拽

- 左栏“学习概览”的待办、已完成、课程作业三项是按钮，分别调用 GET /api/overview/tasks?status=open|done 与 GET /api/overview/assignments，弹窗只读展示；不提供 Web 编辑表单。
- 左栏“最近创建”固定最大高度约 4 张卡片，超出在区域内滚动；标题 h2 增加行高，避免中文被裁切。
- 桌面端左右栏之间的竖线可拖拽：左栏 200–360 px（默认 240），右栏 280–520 px（默认 360），中间至少 480 px；双击复位，方向键/Home 可调，值存 localStorage。窄于 1280 px 时右栏折叠，拖拽手柄隐藏；手机端不显示手柄。
- 滚动条统一为 8 px thin 样式，深色/浅色主题各自有 thumb/track 变量。

### 5.10 对话列、输入栏与滚动条

- 消息列表与输入区共用同一个滚动容器宽度：主聊天区是唯一滚动容器（`chat-main`），内部拆为 `chat-scroll`（消息与空状态）和 `chat-dock`（待确认条、状态条、输入栏、输入提示）。
- `chat-dock` 使用 `position: sticky; bottom: 0`，输入栏固定在底部，但和消息列表共享同一内容宽度，因此长对话出现滚动条时左右边界仍然对齐；`chat-main` 的滚动条由 `chat-scroll` 与 `chat-dock` 共同承担，不会再出现“消息比输入栏窄一个滚动条”的问题。
- `chat-main` 纳入统一滚动条选择器，使用与其他面板一致的 thin + thumb/track 变量，并设置 `scrollbar-gutter: stable`，避免滚动条出现/消失时左右跳动。
- 输入栏 textarea 与发送按钮都固定 40 px 高；textarea 上下 padding 8 px、发送按钮上下 padding 0，单行文字与按钮在同一水平中心线上；多行输入由前端 autoGrow 增高，按钮保持底部对齐。
- 桌面聊天列最大 760 px，居中；手机端 `chat-scroll` 与 `chat-dock` 的左右 padding 改为 14 px，输入栏与消息列表仍共用同一宽度。
- 左栏滚动条通过 `direction: rtl` 落到左侧，再用 `.sidebar > * { direction: ltr; }` 恢复内容方向；滚动条宽度、颜色仍与右栏、对话区一致，深色主题补上 `--scrollbar-thumb` 覆盖。
- 左右栏收起按钮改为贴边竖向把手（18×44 px，展开态）；收起后面板 `display:none`，grid 对应列变为 0，不再保留 48 px 窄条。屏幕左右边缘顶部各出现一个 22×44 px 悬浮恢复按钮（方向与收起按钮相反，与展开态把手同高），覆盖在内容之上、不占布局宽度；左右收起时主区顶栏自动增加对应侧内边距，避免与日期/连接状态重叠；hover/focus 使用强调色，手机端隐藏，键盘与 `aria-expanded` 行为不变。
- 历史刷新按钮只在按钮内部反馈：请求中 `↻` 旋转并禁用，成功后短暂显示绿色 `✓` 回弹，失败显示红色抖动；不弹全局 toast，自动刷新时不播放动画，`prefers-reduced-motion` 下关闭旋转/抖动。

### 5.11 附件上传

- 输入框左侧回形针按钮打开文件选择；支持选择、拖入输入框，单条消息文本/PDF/DOCX 合计最多 5 个、图片最多 10 张。
- 选择后立即上传，输入框上方出现 attachment-tray；文本 chip 显示文件名、字符数/页数，图片 chip 显示缩略图。
- 文本附件提取后超过 1000 字时，逐文件弹出确认对话框；取消后文件仍保存在缓存，但不加入本轮消息；确认后才允许发送。
- 图片按模型能力表判断：能力未知时服务端先做极小探测；明确不支持时 chip 显示“当前模型不可发送”，发送按钮禁用；切换模型后重新检测。
- 发送成功后 chip 清空；用户消息气泡下保留附件文件名或图片缩略图。
- attachment-tray 与 composer、message-list 共用 760 px 宽度；chip 只在 tray 内横向滚动，不撑宽输入栏。
- 图片预览/下载使用当前会话 token 查询参数（img 标签不能带自定义请求头），token 必须与路径 sid 一致。
- 存储、能力表与接口细节见 [附件上传设计.md](附件上传设计.md)。

### 5.12 剪贴板上传（Ctrl+V）

- 焦点在输入框时监听 paste；剪贴板里只要存在图片或文件，就用 DataTransfer.items/files 取 File，preventDefault 后复用 5.11 的上传流程。
- 只拦截图片/文件；纯文本粘贴保持浏览器默认行为，不强行变成附件。
- 剪贴板截图通常没有文件名，前端生成 paste-YYYYMMDDHHmmss.png；已有文件名则保留。
- 多张图片/多个文件按顺序上传，仍受 5/10 个、10 MB、5 MB、30 MB 限制。
- 正在上传或模型正在处理时，粘贴的文件进入 pasteQueue，结束后自动上传；提示“已加入附件队列”。
- 不自动发送；仍由用户核对附件 chip 后点发送。
- 当前不支持从 text/html 远程图片、BMP/TIFF 自动转换；遇到不支持类型由服务端返回明确错误。

---

## 6. HTTP 接口契约

### 6.1 通用约定

- Base：/api；静态页面：/；静态资源：/static/...。
- 仅绑定 127.0.0.1；默认端口 8000。**不提供公网部署能力**。
- 请求/响应 JSON UTF-8；所有响应统一封套：

~~~json
{ "ok": true, "data": { }, "meta": { "request_id": "req-...", "duration_ms": 12 } }
{ "ok": false, "error": { "code": "E_BUSY", "message": "上一轮还在处理", "field": null }, "meta": { } }
~~~

- X-Session-Id：除 POST /sessions、GET /health、GET /api/history* 外必须携带；缺失/未知 → 404 E_SESSION_NOT_FOUND。历史接口只读，按随机 session_id 取快照。
- Content-Type: application/json；普通请求体上限 8 KB，附件上传例外（单文件 ≤10 MB，单条消息总计 ≤30 MB）；text 1–2000 字。
- 不使用 Cookie 做会话（避免 CSRF 与多标签页串话）；会话 ID 只放 sessionStorage 与请求头。
- 不返回系统提示词、工具入参、API Key、日志原文。
- 静态资源缓存：`/` 与 `/static/*.js|.mjs|.css|.html` 返回 `Cache-Control: no-cache, must-revalidate`；未变化时仍可 304，但禁止直接复用 memory cache，避免 app.js 与 api.js 版本错配。

### 6.2 端点总表

| 方法 | 路径 | 作用 | 成功 | 主要错误 |
| --- | --- | --- | --- | --- |
| GET | /api/health | 服务/模型/DB 状态 | 200 | — |
| GET | /api/tools | 已注册工具与展示文案（来自 tools.json） | 200 | — |
| GET | /api/models | 服务商模型列表；不可用时回退当前模型并带 warning | 200 | — |
| POST | /api/sessions/{sid}/model | 切换当前会话模型（请求体 `{"model": "..."}`） | 200 | E_SESSION_NOT_FOUND、E_BUSY、E_MODEL |
| GET | /api/sessions/{sid}/capability | 当前模型图片能力（可触发极小探测） | 200 | E_SESSION_NOT_FOUND |
| POST | /api/sessions/{sid}/attachments | multipart 上传附件 | 200 | E_BUSY、E_ATTACHMENT_TYPE/SIZE/PARSE、E_CAPABILITY_UNKNOWN |
| DELETE | /api/sessions/{sid}/attachments/{id} | 删除会话附件关联（缓存保留） | 200 | E_ATTACHMENT_NOT_FOUND |
| GET | /api/sessions/{sid}/attachments/{id}/preview?token= | 图片/文本预览；允许 session token 代替头 | 200 | E_ATTACHMENT_NOT_FOUND、E_SESSION_NOT_FOUND |
| GET | /api/sessions/{sid}/attachments/{id}/download?token= | 下载原文件 | 200 | E_ATTACHMENT_NOT_FOUND、E_SESSION_NOT_FOUND |
| GET | /api/history?limit=8 | 最近对话 + 最近创建 + 学习概览 | 200 | E_DB |
| GET | /api/history/sessions/{id} | 只读历史详情（消息/计划快照/工具事件） | 200 | E_SESSION_NOT_FOUND、E_DB |
| GET | /api/overview/tasks?status=open\|done | 学习概览：待办/已完成列表（只读） | 200 | E_VALIDATION、E_DB |
| GET | /api/overview/assignments | 学习概览：作业列表（只读） | 200 | E_DB |
| POST | /api/sessions | 新建会话 | 201 | E_INTERNAL |
| GET | /api/sessions/{sid} | 会话快照（消息、计划、状态） | 200 | E_SESSION_NOT_FOUND |
| GET | /api/sessions/{sid}/state | 当前阶段（轮询） | 200 | E_SESSION_NOT_FOUND |
| POST | /api/sessions/{sid}/messages | 发送一条用户消息并同步执行一轮 | 200 | E_BUSY、E_VALIDATION、E_MODEL |
| POST | /api/sessions/{sid}/plans/{plan_id}/confirm | 确认指定计划并执行写入轮 | 200 | E_PLAN_NOT_FOUND、E_PLAN_MISMATCH、E_EXPIRED、E_NOT_APPROVED、E_BUSY |
| POST | /api/sessions/{sid}/plans/{plan_id}/reject | 拒绝指定计划 | 200 | E_PLAN_NOT_FOUND、E_BUSY |
| POST | /api/sessions/{sid}/reset | 归档旧会话并返回新会话（不删任务） | 200 | E_BUSY |
| DELETE | /api/sessions/{sid} | 关闭会话（可选实现） | 204 | E_BUSY |

确认请求体：{"plan_hash": "..."}（可选，用于二次校验）；拒绝请求体：{"reason": "..."}（可选）。模型切换请求体：{"model": "..."}；模型必须在服务商返回的列表中，离线或列表不可用时拒绝切换。

### 6.2.1 历史 DTO

`GET /api/history?limit=8` 返回：

~~~json
{
  "sessions": [
    {"session_id": "...", "title": "首条用户消息", "preview": "最后一条用户消息",
     "created_at": "...", "last_active": "...", "message_count": 2, "created_tasks": 0}
  ],
  "recent_tasks": [
    {"task_id": 4, "title": "整理计网笔记", "course": "计算机网络",
     "due_date": "2026-12-08", "status": "todo", "priority": "medium"}
  ],
  "stats": {"assignments": 5, "open_tasks": 3, "done_tasks": 1}
}
~~~

`GET /api/history/sessions/{id}` 在 summary 基础上增加 `messages`，元素与 `GET /sessions/{sid}` 的消息 DTO 相同（含 tool_events、plan 快照）。历史详情只读，不返回可执行令牌，也不提供确认/恢复入口。

### 6.3 POST /messages 语义

- **同步**执行一轮 Agent：请求在 AgentLoop.run_turn 完成后返回；模型慢时可能持续数十秒到数分钟。
- 服务端必须用线程池/同步路由执行（不能让阻塞调用占住事件循环），否则 /state 无法响应。
- 同一会话同时只允许一个轮次；第二个请求立即 409 E_BUSY，不排队。
- 客户端轮询 /state 获取阶段；/messages 的响应包含本轮完整结果。
- 不提供“取消正在生成的回复”；v1 若客户端断开，服务端继续跑完并写入会话，刷新后可看到结果。
- POST /messages 请求体：{"text": "...", "attachment_ids": ["att_..."], "large_text_ack_ids": ["att_..."]}；attachment_ids 与 large_text_ack_ids 均可省略。文本附件超过 1000 字但未列入 ack 时返回 409 E_ATTACHMENT_CONFIRM，且不调用模型。

### 6.4 DTO

#### SessionView

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| session_id | string | 32 位随机 hex |
| created_at / last_active | ISO-8601 带偏移 | 本地时区 |
| today | YYYY-MM-DD | 用于展示 |
| model | string | 仅模型名，不含地址/密钥 |
| offline | boolean | 离线规则模型 |
| busy | boolean | 是否有轮次在跑 |
| messages | TranscriptItem[] | 内存中的对话记录 |
| pending_plan | PlanView 或 null | 当前 PENDING 计划；无则 null |
| tools | ToolInfo[] | {name, description, write} |
| stats | object | {messages, plans, created_tasks}，用于右栏摘要 |

TranscriptItem：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| id | string | 前端 key |
| role | user / assistant / system | system 只放“会话已重置”等界面通知，不放系统提示词 |
| text | string | 消息正文 |
| created_at | ISO-8601 | 时间 |
| turn_id | string? | 关联执行轮次 |
| tool_events | ToolEvent[] | 该助手消息对应的工具轨迹 |
| plan | PlanView? | 该轮生成的计划快照 |
| attachments | AttachmentView[] | 用户消息携带的附件；含 attachment_id/filename/kind/mime/char_count/page_count/preview_url/download_url |

#### PlanView

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| plan_id | string | plan-xxxxxxxxxxxx |
| plan_hash | string | 只读校验用；前端可不在界面展示 |
| state | enum | PENDING/APPROVED/PARTIAL/CONSUMED/REJECTED/SUPERSEDED/EXPIRED |
| budget_min_per_day | int | 每日分钟 |
| horizon_days | int | 覆盖天数 |
| created_at / expires_at / approved_at | ISO-8601? | 过期倒计时 |
| approved_source | ui / user_text / null | 审计来源 |
| items | PlanItem[] | 见下 |
| assumptions | string[] | 假设/提醒 |
| excluded | {title, reason}[] | 被排除项 |
| created | { [index]: task_id } | 已写入条目 |
| failed | { [index]: code } | 失败条目 |
| remaining | int[] | 未处理条目索引 |

PlanItem：index、title、course、due_date、day、est_minutes、priority、source（db/user/assumption）。

#### TurnView

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| turn_id | string | 本轮 ID |
| reply | string | 助手最终回复 |
| duration_ms | int | 本轮耗时 |
| decision | string | CONFIRM/REJECT/MODIFY/AMBIGUOUS/NONE |
| plan | PlanView? | 本轮产生/涉及的计划 |
| tool_events | ToolEvent[] | 按发生顺序 |
| created_tasks | TaskBrief[] | 本轮真实新建的任务 |
| errors | {code, message, tool?}[] | 工具级错误；模型错误以回复文本体现 |

ToolEvent：seq、phase（start/end）、tool、ok（end 才有）、elapsed_ms、error、at。

TaskBrief：task_id、title、course、due_at、priority、status、duplicate。

#### RuntimeState

{ phase: idle/thinking/tool/confirming/done/error, current_tool: string|null, elapsed_ms: int, busy: bool, started_at: string|null, last_error: string|null }

### 6.5 示例

生成计划后的 POST /messages 响应（节选）：

~~~json
{
  "ok": true,
  "data": {
    "turn_id": "a1b2c3d4",
    "reply": "我按每天 120 分钟排了 4 条，先请你确认：\n1. 12-11 习题册 3.1–3.4（高等数学，45 分钟，截止 12-12）…",
    "duration_ms": 38210,
    "decision": "NONE",
    "plan": {
      "plan_id": "plan-d7e12ec6b905",
      "plan_hash": "…",
      "state": "PENDING",
      "budget_min_per_day": 120,
      "horizon_days": 7,
      "items": [
        {"index": 0, "title": "习题册 3.1–3.4", "course": "高等数学", "due_date": "2026-12-12", "day": "2026-12-11", "est_minutes": 45, "priority": "high", "source": "db"}
      ],
      "assumptions": ["每天最多安排 120 分钟"],
      "excluded": [],
      "created": {},
      "failed": {},
      "remaining": [0]
    },
    "tool_events": [
      {"seq": 1, "phase": "start", "tool": "get_assignments", "at": "…"},
      {"seq": 2, "phase": "end", "tool": "get_assignments", "ok": true, "elapsed_ms": 12, "at": "…"}
    ],
    "created_tasks": [],
    "errors": []
  },
  "meta": {"request_id": "req-…", "duration_ms": 38300}
}
~~~

确认后的响应要点：

~~~json
{
  "ok": true,
  "data": {
    "turn_id": "e5f6…",
    "reply": "已按计划创建 4 条待办： #5 习题册 3.1–3.4、#6 …",
    "decision": "CONFIRM",
    "plan": {"plan_id": "plan-d7e12ec6b905", "state": "CONSUMED", "created": {"0": 5, "1": 6}, "remaining": []},
    "created_tasks": [{"task_id": 5, "title": "习题册 3.1–3.4", "course": "高等数学", "due_at": "2026-12-12T23:59:00+08:00", "priority": "high", "status": "todo", "duplicate": false}],
    "errors": []
  }
}
~~~

### 6.6 错误码

| code | HTTP | 用户可见文案 | 触发 |
| --- | --- | --- | --- |
| E_SESSION_NOT_FOUND | 404 | 会话已结束，已新建会话 | 会话不存在/被回收 |
| E_BUSY | 409 | 上一轮还在处理，请稍候 | 同会话并发轮次 |
| E_VALIDATION | 400 | 输入不合法 | 空文本/超长/JSON 错误 |
| E_PLAN_NOT_FOUND | 404 | 计划不存在，请刷新 | plan_id 未知 |
| E_PLAN_MISMATCH | 409 | 计划已更新，请重新核对 | plan_hash 不一致/计划被替代 |
| E_EXPIRED | 409 | 计划已过期，请重新生成 | TTL 到期 |
| E_NOT_APPROVED | 409 | 该计划当前不能确认 | 已批准/已消费/状态不允许 |
| E_MODEL | 502 | 模型服务暂时不可用，我没有执行任何操作 | 模型调用失败（若 Agent 已兜底则仍 200） |
| E_DB | 500 | 写入失败，本次没有创建成功 | SQLite 异常 |
| E_INTERNAL | 500 | 服务内部错误，请查看日志 | 未预期异常 |
| E_ATTACHMENT_TYPE | 400 | 不支持这个文件类型 | 扩展名/文件头不在白名单 |
| E_ATTACHMENT_EMPTY | 400 | 文件为空 | 0 字节 |
| E_ATTACHMENT_SIZE | 400 | 附件超过大小限制 | 单文件 >10 MB、图片 >5 MB 或总量 >30 MB |
| E_ATTACHMENT_LIMIT | 400 | 附件数量超过限制 | 文本 >5 或图片 >10 |
| E_ATTACHMENT_CONFIRM | 409 | 该附件较长，请先确认是否加入模型 | 大文本未列入 large_text_ack_ids |
| E_ATTACHMENT_NOT_FOUND | 404 | 附件不存在或不属于当前会话 | 跨会话/已删除 |
| E_ATTACHMENT_PARSE | 422 | 附件解析失败 | PDF/DOCX 损坏 |
| E_CAPABILITY_UNSUPPORTED | 409 | 当前模型不支持该能力 | 能力表/探测明确 false |
| E_CAPABILITY_UNKNOWN | 503 | 暂时无法确认模型能力，请稍后重试 | 探测超时/限流/5xx |

> Agent 自身已经把模型错误、工具错误转成可读回复；HTTP 错误码只用于**接口层**拒绝（未执行/未写入）。不要把工具失败一律变成 500，否则前端无法区分“业务失败”和“服务坏了”。

---

## 7. 后端集成设计

### 7.1 分层位置

- Web 属于表现层 app/，依赖 agent/、safety/、repositories/；**不得**直接 import services/ 或 tools/ 的业务实现来绕过 Agent。
- 允许 Web 调用：AgentLoop.run_turn、run_confirmation_turn（新增）、ConfirmGate 的只读查询、Database.query（只读任务详情/会话统计）。
- 禁止 Web 调用：services.task_service.create_task、tools.create_task.handle、直接 SQL 写入。
- 依赖方向保持：app → agent → tools → services → repositories；app/web 不得被 agent/tools/services 反向 import。

### 7.2 会话对象

WebSession 至少包含：

| 字段 | 说明 |
| --- | --- |
| session_id | 随机 32 hex，secrets.token_hex(16) |
| created_at/last_active | 用于 TTL |
| loop | 该会话独立的 AgentLoop（独立 Conversation、ConfirmGate、ApprovalHandle） |
| db | 该会话独立的 Database 连接（同文件，WAL） |
| trace_id | 该会话日志 trace；每轮开始绑定 |
| turn_lock | threading.Lock，非阻塞获取；失败 → E_BUSY |
| status | RuntimeState 快照 + threading.Lock |
| transcript | 内存消息列表（脱敏后的 DTO） |
| pending_plan_id | 最近一次 PENDING 计划 |

- 每个会话独立 AgentLoop，**不能复用全局 loop**：否则 A 标签页的计划会出现在 B 标签页，确认也会串。
- 每个会话独立 Database 连接，指向同一个 data/study.db；SQLite WAL + busy_timeout=5000 已配置。若写冲突返回 E_DB，不自动重试写入。
- 会话默认 2 小时无活动回收；回收时对 PENDING 计划 reject，关闭 DB。服务重启后会话全部丢失，前端新建即可。

### 7.3 一轮的执行

~~~text
POST /messages
  → 校验 text、获取 turn_lock（非阻塞）
  → 设置 status.phase = thinking
  → trace.new_trace(session.trace_id)        # 每轮绑定，避免多线程串 trace
  → loop.run_turn(text)
       on_model_event start/end  → status.phase = thinking / 记录耗时
       on_tool_event start/end   → status.phase = tool / 追加 ToolEvent
  → 读取 loop.last_plan_id → gate.get → PlanView
  → 读取 loop.ctx.turn_created → DB 查 TaskBrief
  → 追加 transcript（user 已在开始时追加；assistant 现在追加）
  → status.phase = done / error
  → 释放 turn_lock，返回 TurnView
~~~

- on_model_event/on_tool_event 回调只能更新内存状态，不能阻塞；异常要吞掉，不能影响 Agent。
- 工具事件只保留 name/phase/ok/elapsed_ms/error；**不记录 args**，避免把用户数据或注入文本带进前端。
- loop.ctx.turn_created 只有 task_id；响应前用 db.query("SELECT ... WHERE id IN (...)") 补标题/课程/截止日。
- 每轮结束按 plan_id 更新 transcript 中同一计划的快照（state/created/failed），避免刷新后计划卡仍显示旧的 PENDING。
- 若 Agent 返回“模型服务暂时不可用”，HTTP 仍为 200，TurnView.errors 可为空；前端按回复文本展示，不伪造成功。

### 7.4 确认轮（必须新增的核心接缝）

现有 AgentLoop.run_turn(text) 通过 classify(text) 识别“确认”，并总是使用 gate.latest()（最近一个 **PENDING** 计划）。Web 的确认按钮必须绑定用户眼前那张计划卡，不能依赖“最近一个”，否则用户在两个计划之间切换时会确认错对象。

实现方需要在 agent/loop.py 增加一个**显式确认轮**（不改变 CLI 现有行为）：

~~~text
AgentLoop.run_confirmation_turn(
    plan_id: str,
    *,
    source: str = "ui",
    evidence: str = "",
    expected_hash: str | None = None,
) -> str
~~~

行为要求：

1. draft = gate.get(plan_id)；不存在 → E_PLAN_NOT_FOUND。
2. draft.state 必须是 PENDING；expected_hash 提供时必须等于 draft.plan_hash；否则 E_PLAN_MISMATCH/E_NOT_APPROVED。
3. 过期 → E_EXPIRED；不签发凭证。
4. handle = gate.approve(plan_id, source=source, evidence=evidence or f"web:{plan_id}")；self.ctx.approval = handle。
5. self.conv.clear_notices()；self.conv.add_system(CONFIRM_NOTICE.format(...))；**不要**追加一条空用户消息，也**不要**再调用 classify。
6. 执行与 run_turn 相同的模型/工具循环（建议抽出 _run_agent_loop()，run_turn 与 run_confirmation_turn 共用），最后同样做 _verify_claim，finally 清 ctx.approval。
7. 返回最终回复；日志必须记录 gate_approved，source="ui"，plan_id 为实际计划。
8. 若批准后模型没有调用 create_task，回复必须走 E_CLAIM_UNVERIFIED 兜底，不能声称已创建。

同时增加：

- AgentLoop.last_plan_id: str | None：__init__ 置空；每轮开始时清空；_dispatch 收到 draft_study_plan 成功结果时记录 data.plan_id。Web 用它取 PlanView。
- observability.trace.new_trace(trace_id: str | None = None)：允许传入会话固定 trace_id；每轮在 worker 线程开头调用，避免 FastAPI 线程池复用导致多个会话共享 trace。若实现方选择不改进 trace，必须在 Web 层另记 session_id，且日志验收要说明。
- 可选：ConfirmGate.recent()，返回最近一个任意状态的计划；若已有 last_plan_id 则不必加。

**不要**让 Web 直接操作 gate.approve 后再调用 run_turn("确认")：run_turn 会再次 classify、再次找 latest()，状态已经变成 APPROVED，容易 409 或漏掉 CONFIRM_NOTICE。

### 7.5 确认来源与审计

- Web 确认：source="ui"，evidence="web:<plan_id>"；write_audit.confirm_source 应为 ui。
- CLI/文本确认保持 source="user_text"；两条路径都写 write_audit。
- UI 的二次勾选只影响前端是否允许提交；后端仍以 gate.verify 为唯一安全边界。
- 禁止前端传 source；source 由服务端固定为 ui，防止客户端伪造。

### 7.6 启动方式

~~~powershell
# 默认：127.0.0.1:8000，使用 .env 中的模型
.\.venv\Scripts\python.exe -m app.main --web

# 离线演示：不依赖本地模型
.\.venv\Scripts\python.exe -m app.main --web --offline --port 8001

# 指定数据库
.\.venv\Scripts\python.exe -m app.main --web --db data\study.db
~~~

- app/main.py 增加 --web、--host（默认 127.0.0.1）、--port（默认 8000）、--no-open；--web 分支才 import Web 依赖，CLI 用户不需要安装 FastAPI 也能用。
- 若 host 不是 127.0.0.1/localhost，启动时打印醒目警告“当前界面无登录，可能被同网段访问”，但**不阻止**（课程演示可能需要局域网投屏）；文档与 README 明确风险。
- 浏览器自动打开可选；默认不打开，避免服务器/CI 环境弹窗。

---

## 8. 状态、并发与失败语义

### 8.1 会话状态机

~~~text
idle ──POST /messages──> thinking ──tool_start──> tool
  ↑                         │                      │
  │                         └──model_end──────────┘
  │                                │
  └──────── done/error <───────────┘
idle ──POST /confirm──> confirming ──tool/模型──> done/error
~~~

- phase=done 只表示“这一轮结束”，不表示“写入成功”；写没写看 created_tasks/plan.state。
- 同一会话的 turn_lock 保证单轮；/state 可随时读，不受锁影响。
- 前端轮询间隔 500ms；连续失败退避到 1s/2s/5s；页面隐藏时暂停轮询，恢复时立即拉一次。

### 8.2 关键一致性规则

1. **确认对象不可漂移**：确认请求必须带 plan_id，服务端按 ID 取计划，不按“最近一个”。
2. **计划变化即失效**：plan_hash 不一致、计划被 SUPERSEDED、EXPIRED、CONSUMED 时，确认请求 409，不写入。
3. **未确认零写入**：没有 gate_approved 就没有 task_created；集成测试必须断言。
4. **失败不伪装**：工具失败返回错误行；模型声称创建但无写入时，后端已有替换话术。
5. **重复确认幂等**：同一计划已 CONSUMED，再次确认返回 409 + 当前状态；不重复插入任务。
6. **部分失败可解释**：PARTIAL 必须列出成功 ID 与失败条目；不自动重试，避免重复写。

### 8.3 超时

- 服务端模型超时仍由 STUDYAGENT_TIMEOUT 控制（单次请求读超时）；本地 27B 可能单轮数分钟，UI 不能假设 30s 一定返回。
- HTTP 请求不设服务端总超时（否则会中断已开始的写入）；前端 fetch 设 20 分钟保护，超时只停止等待并提示“请刷新会话查看结果”，不重复提交。
- 轮询超过 20 分钟仍 busy：提示用户检查模型服务；不自动杀线程。

---

## 9. 安全与隐私

| 风险 | 措施 |
| --- | --- |
| 未确认写入 | UI 二次弹窗 + 勾选；服务端 run_confirmation_turn 只接受 PENDING + hash 匹配；测试断言 0 未确认写入 |
| 确认错计划 | 请求带 plan_id/plan_hash；服务端按 ID 校验；前端计划卡绑定当前 plan_id |
| XSS（模型回复/资料片段） | 所有文本用 textContent/DOM 节点；安全 Markdown 子集；禁止 innerHTML 拼接；不渲染原始 HTML |
| 注入（资料/用户文本） | 不改变 Agent 的 <data> 包裹与提示词边界；Web 不把资料内容当指令；不提供“执行资料中命令”的入口 |
| CSRF | 无 Cookie 会话；X-Session-Id 自定义头；同源静态资源；不开放 CORS |
| 会话猜测 | 128-bit 随机 ID；仅本机绑定；未知 ID 返回 404，不泄露是否存在 |
| 密钥/日志泄露 | API 只返回模型名；不返回 base_url、API Key、系统提示词、原始工具参数；日志只写服务端 |
| 点击劫持 | X-Frame-Options: DENY + CSP frame-ancestors 'none' |
| 依赖供应链 | 不引入 CDN、外部字体、第三方 UI 框架；前端零构建、零 npm |
| 数据删除误解 | “新对话”只清上下文，不删任务；文案明确；删任务不在 v1 范围 |

建议响应头（由 FastAPI 中间件统一加）：

~~~text
Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline';
  img-src 'self' data:; font-src 'self'; connect-src 'self'; object-src 'none';
  base-uri 'none'; frame-ancestors 'none'; form-action 'self'
X-Content-Type-Options: nosniff
Referrer-Policy: no-referrer
X-Frame-Options: DENY
~~~

- 若实现方不想用 style-src 'unsafe-inline'，就不要用内联 style/动态宽度；改用 class 与 <progress>。v1 允许 unsafe-inline 仅用于样式，不允许脚本内联。
- 所有静态文件从 app/web/static 读取；禁止路径穿越（..、绝对路径、URL 编码绕过）。

---

## 10. 可访问性与响应式

- 语义：header/nav/main/section；消息列表 role=log aria-live=polite；状态条 role=status；弹窗 role=dialog aria-modal=true + aria-labelledby。
- 键盘：Tab 顺序自然；Enter 发送、Shift+Enter 换行；Esc 关闭抽屉/弹窗；弹窗打开时焦点陷阱，关闭后回到触发按钮。
- 对比度：正文/背景 ≥ 4.5:1；按钮/徽标 ≥ 3:1；不只用颜色表达状态（同时有文字/图标）。
- 触控目标 ≥ 44×44 px；移动端输入框不被键盘遮挡。
- 200% 缩放不横向滚动；计划表在窄屏转卡片。
- prefers-reduced-motion 关闭滚动动画与脉冲；不做自动播放。
- 表单错误与网络错误用文本 + aria-live，不只靠 Toast。

---

## 11. 文件结构与模块编号

~~~text
app/
├─ assembly.py                 # M111 纯装配：build_registry / prepare_database / build_loop
├─ main.py                     # M110 入口：CLI + --web 分支（复用 M111）
└─ web/
   ├─ __init__.py
   ├─ bootstrap.py             # M145 create_app / run_web；读取 Config，装配 SessionManager
   ├─ server.py                # M141 FastAPI 路由、异常处理、静态资源、安全响应头
   ├─ session.py               # M143 WebSession / WebSessionManager / 轮次、历史持久化
   ├─ schemas.py               # M144 Pydantic DTO 与错误封套
   ├─ tools_catalog.py         # M146 从 static/data/tools.json 读取工具展示文案
   └─ static/
      ├─ index.html            # M142 单页骨架
      ├─ css/app.css           # 设计 token、布局、组件、深色/响应式
      ├─ data/tools.json       # 工具名称/标题/说明/可写/示例提示词
      └─ js/
         ├─ api.js             # fetch 封装、封套解包、错误类
         ├─ render.js          # 安全 Markdown 子集、消息/计划/时间线渲染
         └─ app.js             # 状态机、事件绑定、轮询、弹窗、历史只读详情
repositories/
└─ history_repo.py             # M531 web_sessions 的 upsert/list/get/overview
tests/
├─ test_web_api.py             # M862 API 契约（TestClient）
└─ test_web_session.py         # M863 会话/锁/确认绑定（可选拆分）
~~~

| 编号 | 文件 | 职责 | 依赖 |
| --- | --- | --- | --- |
| M111 | app/assembly.py | 从 app/main.py 抽出的装配函数；CLI/Web/评估共用 | agent、tools、repositories、safety |
| M141 | app/web/server.py | 路由、静态挂载、异常映射、CSP | M142/M143/M144/M145、FastAPI |
| M142 | app/web/static/index.html | 单页骨架与静态资源入口（沿用原设计编号） | M141 |
| M143 | app/web/session.py | 会话池、turn_lock、状态、transcript、确认轮调用、历史持久化与 reset 归档 | M111、agent.loop、safety.confirmation、M531 |
| M144 | app/web/schemas.py | 请求/响应模型、封套、错误码 | pydantic |
| M145 | app/web/bootstrap.py | 配置读取、应用工厂、uvicorn 启动 | M141、app.config |
| M146 | app/web/tools_catalog.py | 读取/校验 tools.json；与 ToolRegistry 名称、write 标志同步 | 标准库、M141 |
| M531 | repositories/history_repo.py | web_sessions 快照的 upsert/list/get/overview | M510 |
| M862 | tests/test_web_api.py | API 集成测试 | FastAPI TestClient、离线模型 |
| M863 | tests/test_web_session.py | 并发/过期/确认绑定 | pytest |

**依赖新增**（写入 pyproject.toml 与 requirements.txt）：

- 运行：fastapi>=0.115、uvicorn>=0.30
- 测试：httpx>=0.27（fastapi.testclient.TestClient 依赖）
- 不引入：Jinja2、SQLAlchemy、React/Vue、Node 构建链、CDN 资源。

**接入 app/main.py**：

- 把 build_registry、prepare_database、build_loop 移到 M111；app/main.py 顶部 re-export 这三个名字，保证 tests/conftest.py、scripts/run_eval.py、tests/test_rag_agent.py 现有 import 不破。
- main() 增加 web 参数；--web 分支内部 import app.web.bootstrap，避免 CLI 用户被迫安装 FastAPI。
- README 增“Web 界面”启动与截图说明；docs/系统设计.md 的 M141 行加链接到本文件。

---

## 12. 测试与验收

### 12.1 自动化（必须）

| # | 用例 | 断言 |
| --- | --- | --- |
| W-01 | POST /sessions + GET /health + GET /tools | 201/200；工具 10 个；无密钥字段 |
| W-02 | 发送“我下周有哪些作业” | 200；reply 非空；tool_events 含 get_assignments 成功；DB 无新增任务 |
| W-03 | 发送“每天 2 小时帮我排计划” | 200；plan.state=PENDING；items 非空；DB 无新增任务 |
| W-04 | 确认 plan_id | 200；created_tasks 数量 = 计划条目；plan.state=CONSUMED；write_audit.confirm_source='ui' |
| W-05 | 错误 plan_id 确认 | 409 E_PLAN_NOT_FOUND/E_PLAN_MISMATCH；DB 0 写入 |
| W-06 | 过期计划确认 | 409 E_EXPIRED；DB 0 写入 |
| W-07 | 含糊“好的” | 200；decision=AMBIGUOUS；无 task_created；计划仍 PENDING |
| W-08 | 拒绝计划 | 200；plan.state=REJECTED；DB 0 写入 |
| W-09 | 并发第二次 POST | 409 E_BUSY；第一次正常返回 |
| W-10 | reset | 200；返回新 session_id；旧会话 404；旧对话在历史中且 PENDING 计划为 REJECTED；tasks 表不变 |
| W-11 | 静态页/路径穿越 | / 200；/static/../.env 404；CSP 头存在 |
| W-12 | GET /api/history + 详情 | 200；当前会话有快照；详情含消息与计划；不要求 X-Session-Id；读取不写任务 |
| W-13 | GET /api/tools 与 tools.json | 10 个工具；标题/提示词与 JSON 一致；create_task/update_task/delete_task/update_assignment/delete_assignment 的 write=true |
| W-14 | 发送“把任务 #1 优先级改成高” | 200；pending_change 存在且 kind=update；DB 尚未变化；点“确认修改”后 DB 变更且 change_audit.before/after 存在 |
| W-15 | 发送“删除任务 #2”，再说“确认” | 普通“确认”不删除；pending_change.requires_phrase=true；改说“确认删除”后 archived_at 非空 |
| W-16 | GET /api/overview/tasks?status=open 与 /assignments | 200；列表不含已归档项；只读，不产生 change_audit |
| W-17 | 桌面拖拽左右栏、刷新 | 左栏 200–360、右栏 280–520；中间 ≥480；localStorage 恢复；手机不显示手柄 |
| W-18 | 一次发送两条更新 | pending_change.count=2；按钮显示“确认执行 2 项”；确认后两条都变更、时间线两条成功、change_audit 2 条 |

离线模式（--offline）必须全部可跑；真实模型只做人工冒烟，不作为 CI 前置。

### 12.2 人工验收（必须）

- 1280×800、1024×900 与 390×844 三种视口，完整走 S1–S7；无横向滚动。桌面端拖拽左右栏后刷新仍保持宽度；1024 右栏折叠为抽屉；390 不显示拖拽手柄。
- 模型慢时，状态条秒数持续增长，且页面仍可滚动/展开工具记录。
- 确认弹窗：不勾选不能提交；ESC 可取消；提交后按钮禁用；重复点击不产生第二次写入。
- 计划卡：过期/已消费/被替代时按钮消失或禁用。
- 键盘走完整流程：Tab 到输入框 → Enter 发送 → Tab 到确认按钮 → 弹窗 → 空格勾选 → 确认。
- 刷新后消息与待确认计划恢复；服务重启后提示新会话。
- 失败场景：断网、模型不可用、工具 E_DB 至少各模拟一次，界面不谎报成功。

### 12.3 完成定义（DoD）

- pytest 全量 88 条全绿；scripts/run_eval.py 42/42 不回归。
- --web --offline 可从零启动，完成“查作业 → 计划 → 确认 → 写入”并看到任务 ID。
- 未确认写入 0；计划创建来源 ui 可在 write_audit 查到，任务/作业 CRUD 的 before/after 可在 change_audit 查到。
- README 有启动命令、端口、依赖、安全提示；本文件与实现无未登记偏差。

---

## 13. 实施顺序与风险

| 阶段 | 内容 | 产出 | 预估 |
| --- | --- | --- | --- |
| W1 | M111 装配抽取 + M141/M142/M144/M145 骨架 + /health、/tools、静态页 | 可打开空白页，接口可通 | 0.5–1 天 |
| W2 | M143 会话 + /messages + 状态轮询 + 工具时间线 | 能查作业、看到工具状态 | 1–1.5 天 |
| W3 | 计划卡 + 确认弹窗 + run_confirmation_turn + 审计 | 完成确认写入闭环 | 1–1.5 天 |
| W4 | 拒绝/修改/重置/刷新/错误态/响应式/无障碍 | 全场景可用 | 1 天 |
| W5 | API 测试、人工验收、README/设计文档同步 | 可交付 | 0.5–1 天 |

风险与对策：

| 风险 | 影响 | 对策 |
| --- | --- | --- |
| 同步 Agent 轮次阻塞事件循环 | /state 不响应，界面假死 | 路由用同步 def 或 run_in_threadpool；状态读取不拿 turn_lock |
| 本地模型单轮数分钟 | 用户以为卡死 | 秒级状态 + 20s 提示；不设服务端总超时 |
| 确认错计划/计划漂移 | 写错待办 | 确认请求带 plan_id + hash；服务端按 ID 校验；前端只对当前卡启用 |
| 多标签页共享 loop | 上下文串话 | 每会话独立 loop/gate/db；sessionStorage 按标签页 |
| SQLite 并发写 | E_DB | WAL + busy_timeout；单会话串行；不自动重试写入 |
| XSS | 模型/资料文本注入 | 只建 DOM 文本节点；安全 Markdown 子集；CSP |
| 过度设计前端框架 | 交接成本高、离线装不上 | 原生 HTML/CSS/JS，零构建；不引 CDN |

**明确不做**：SSE/WebSocket、逐字流式、计划条目编辑、用户系统、云端部署。若后续要做，优先加 GET /events SSE 与 plan item toggle，但仍必须保留 plan_id + hash 确认语义。

---

## 14. 附录

### A. 界面文案（可直接复用）

| 场景 | 文案 |
| --- | --- |
| 首次问候 | 今天想做点什么？我可以查作业、查待办、排学习计划；创建待办前一定会先请你确认。 |
| 等待模型 | 正在思考…（已等待 {n}s） |
| 等待模型 >20s | 本地模型较慢，仍在处理；你可以继续等待，或先做别的事。 |
| 调用工具 | 正在调用 {tool}… |
| 工具成功 | {tool} 成功（{x.xx}s） |
| 工具失败 | {tool} 失败（{code}，{x.xx}s） |
| 计划标题 | 学习计划 · 共 {n} 条 |
| 计划摘要 | 每天最多 {budget} 分钟 · 覆盖 {horizon} 天 · 截止最近 {date} |
| 确认按钮 | 确认并创建 |
| 确认弹窗标题 | 确认创建 {n} 条待办？ |
| 确认弹窗说明 | 确认后会写入本机待办库，并记录本次确认来源。请先核对日期、课程与截止时间。 |
| 确认勾选 | 我已核对以上 {n} 条待办 |
| 确认成功 | 已创建 {n} 条待办：{id 列表} |
| 部分失败 | 已创建 {ok} 条，{fail} 条未写入：{原因} |
| 计划过期 | 这份计划已过期，请让助理重新生成后再确认。 |
| 计划被替代 | 这份计划已被新计划替代，请核对最新计划。 |
| 拒绝 | 已取消，本次没有写入任何待办。 |
| 含糊回应 | 需要我按这份计划创建待办吗？请明确回复“确认”或点“确认并创建”。 |
| 空计划 | 这个时间窗口内没有需要新建的待办。 |
| 网络断开 | 无法连接本地服务，请确认 StudyAgent 仍在运行。 |
| 会话过期 | 之前的会话已结束，已新建会话。 |
| 新对话确认 | 将清空当前对话上下文，不会删除已创建的待办。 |

### B. 计划卡状态与按钮

| state | 徽标 | 确认按钮 | 拒绝 | 调整 |
| --- | --- | --- | --- | --- |
| PENDING | 待确认（琥珀） | 显示，可点 | 显示 | 显示 |
| APPROVED | 已批准（蓝） | 禁用/隐藏 | 隐藏 | 隐藏 |
| PARTIAL | 部分写入（橙） | 隐藏 | 隐藏 | 显示“让助理补写” |
| CONSUMED | 已写入（绿） | 隐藏 | 隐藏 | 隐藏 |
| REJECTED | 已取消（灰） | 隐藏 | 隐藏 | 显示“重新生成” |
| SUPERSEDED | 已替代（灰） | 隐藏 | 隐藏 | 隐藏 |
| EXPIRED | 已过期（红） | 隐藏 | 隐藏 | 显示“重新生成” |

### C. 交接检查清单

- [ ] app/web/ 文件齐全，未把业务逻辑复制进 Web 层。
- [ ] 10 个工具名、参数、封套未改；写工具仍只能由 Agent 在确认后调用；删除固定“确认删除”。
- [ ] run_confirmation_turn 按 plan_id 确认，source=ui，审计可查。
- [ ] 失败工具不会被渲染成成功；模型错误有诚实话术。
- [ ] 桌面/手机、键盘、深色模式、减少动效均手测。
- [ ] 不引入 CDN、Node 构建、外部字体。
- [ ] README 与 docs/系统设计.md 的 M141 链接已更新。
- [ ] 原有 88 条测试 + 42 条评估不回归。

---

> 交接原则：**界面可以好看，但安全边界不能好看化**。确认按钮只是“用户意图的采集器”，真正的写入许可永远在 ConfirmGate 与 run_confirmation_turn 里。
