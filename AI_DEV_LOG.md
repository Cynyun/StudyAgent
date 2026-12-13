# AI_DEV_LOG

记录 AI（DeepSeek Harness / deepseek-flash）在实验三中的参与过程、关键决策与偏差修复。原则：AI 产出必须可复核——每一处"AI 改了设计"都写清原因与验证方式。

## 1. 参与方式

| 阶段 | AI 做的事 | 人工介入 |
| --- | --- | --- |
| 需求分析 | 读取 `D:\SE\实验三.docx`，抽取 P3-F01..F10、3 个必做工具、20 条验收口径、评分项 | 提供 docx、确认范围 |
| 设计 | 先出 `docs/需求分析与系统设计.md`（11 节 + 3 附录）；后拆为 `docs/需求分析.md`（需求基线 + 附录 A）与 `docs/系统设计.md`（设计 + 第 11 章 RAG + 附录 B/C），另出 `docs/RAG方案.md`；6 张 drawio 图（用例/架构/时序/模块/ER/状态机） | 逐图微调布局与文案；确认拆分与 RAG 方案的范围 |
| 实现 | 按设计文档生成 25 个核心 `.py` + `schema.sql`/`seed.sql` | 确认"先设计后编码"的边界，未改业务口径 |
| 测试 | 96 条 pytest、42 条端到端用例、15 条纯检索评估、附件缓存/能力探测、静态资源缓存头、离线规则模型、评估报告生成；真实模型四轮复测 | 提供本地模型服务与嵌入服务 |
| 收尾 | README、本日志、设计文档增量登记；文档差分与 RAG 方案 | 确认“章节号与图号不重排” |

## 2. 时间线（2026-12-03 ~ 12-10）

1. **需求抽取**：用 python-docx 读取实验三.docx，落 `_docx_dump.txt`（临时），确认"端到端成功率 ≥80%、未确认写入必须为 0、不得编造成功"是硬指标。
2. **Demo 勘察**：只读了 `study_agent.py.demo` 与 `demo测试记录.md`。demo 暴露 5 个缺陷（CLI 关键词触发写入、确认永久有效、确认与计划未绑定、自然语言确认弱、无 trace_id/去重），全部写进设计第 8 章迁移表。
3. **设计文档 v1**：先按 `se-index` 路由，再加载 `se-ba-bok` / `se-uml-modeling` / `se-case-studies` / `se-ecp-requirements`。采用 11 字段用例表、三位模块编号（M1xx–M8xx，编号即契约）、ADP 无环依赖。
4. **六张图**：drawio 会话内建 6 页；期间遇到"预览页未连接导致 PNG 导出失败"，用可见浏览器窗口打开预览解决；图号按正文出现顺序重排过一次（时序图从图4 改为图3）。
5. **实现第一批**：数据层（schema/seed/db）、可观测（logger/trace）、安全（confirmation/injection/policy）、时间解析、assignment/task service。
6. **实现第二批**：plan_service、tools 五件套、registry 封套、agent loop/llm_client/prompts/context、app 三件套、scripts、eval、37 条测试（含资料检索 3 条）。
7. **首轮 pytest 1 失败**：`test_write_with_approval_creates_once` 第二次调用被闸门拒绝。根因：第一条写完后 `finish()` 把计划置 CONSUMED，`verify()` 不再放行，幂等分支走不到。修复：在 `tools/create_task.py` 中把"该条目已创建"的检查提到 `verify()` 之前，命中直接返回 `{task_id, idempotent:True}`；仍要求 `ctx.approval.plan_id == plan_id`，避免任意句柄探测。
8. **评估首轮 19/25**：4 条因用例 `max_creates` 默认 0 而失败（实际创建 3 条，属用例预期写错）；2 条 `audit_matches` 失败暴露真实缺陷——手动单条写入没有 `write_audit` 记录。修复：`services/task_service.py` 对手动写入生成 `plan_id = "manual-<uuid12>"` 并一律写审计。之后 25/25。
9. **文档同步**：设计文档补 `exclude_weekdays` 参数、`classify()` 落位说明、闸门真实签名，并新增"附录 C 实现增量与偏差登记"（6 条）。

10. **收尾补全 M440**：初版把资料检索逻辑直接写在 `tools/materials.py`，等于工具层绕过业务层；收尾时抽出 `services/material_service.py`（`search_materials()`/`section_of()`），工具只做参数适配，并补 3 条单测，测试增至 37 条。

11. **真实模型联调（12-04）**：接入本地 llama.cpp + 27B 量化模型，四轮任务（查作业→排计划→含糊回应→确认写入）在第 3 轮开始报 `E_MODEL`，服务端返回 500：`System message must be at the beginning`。根因是运行期通知以 `role="system"` 插入对话中部。修复：通知改 `role="user"` + "系统通知："前缀，`clear_notices()` 按前缀清理，离线规则模型同步识别；新增 `tests/test_context.py` 两条回归；新增 `STUDYAGENT_TIMEOUT`/`STUDYAGENT_RETRIES` 供慢模型调节。复测四轮跑通，写入 #5/#6/#7 且审计 3 条，过程见 `docs/真实模型测试记录.md`。测试增至 39 条。

12. **文档拆分与 RAG 方案（12-10）**：原 `docs/需求分析与系统设计.md` 已 76 KB，按“需求/设计”职责差分为 `docs/需求分析.md`（236 行，第 1 章 + 附录 A）与 `docs/系统设计.md`（1012 行，第 2–11 章 + 附录 B/C），原路径保留一页索引。为不破坏既有引用，章节号、图号、PNG 文件名一律不重排；附录 A 随需求，B/C 随设计。同时按 `RAG提示.md` 落 `docs/RAG方案.md`（511 行）：`search_materials` 工具名与封套不变，改动封闭在 M440，离线建库（chunk 500/60、md5 增量）+ 向量/BM25 混合召回 + RRF，新增 M441/M543/M870/M871。RAG 当时明确为**设计阶段，未实现**，在系统设计附录 C-12 登记（该状态已由第 13 步改变）。

13. **RAG 实施（12-10）**：按方案落地 M441 嵌入客户端、M543 表、M870 索引脚本、M440 三路召回与 M871 检索评估；样例资料 4 篇 / 27 chunks。调参中发现两个实际缺陷：① FTS5 trigram 对 2 字词无效，补中文双字词 LIKE 通道；② section 中的 `>` 截断 `<data source>` 属性，导致正文残片与属性注入风险，改为 HTML 转义。阈值最终定为“词面命中（FTS/双字词）直接保留、纯语义需 0.73”，标题加权默认开但不调模型。回归：47 条单测（第 14 步增至 50 条、第 15 步 52 条、第 16 步 53 条）、37/37 业务评估、15 条检索评估（Recall@5 100%、MRR@5 0.92）全绿。

14. **工具调用状态提示（12-10）**：CLI 调工具时原先整轮黑屏，本地 27B 单轮 20–30 s，无法判断是在思考还是卡死。在 M210 增加可选 `on_tool_event` 回调（默认 `None`），`_dispatch` 前后发 `start/end` 事件（工具名、成功标志、耗时、错误码）；M130 只打印 `→ 正在调用 <tool>…`、`✓ <tool> 成功（耗时）`、`✗ <tool> 失败（错误码，耗时）`，不做工具名中文化、不打印参数与 JSON。新增 3 条单测（成功/失败事件、手动确认重放事件），测试增至 50 条。

15. **嵌入配置改为 .env 驱动（12-10）**：此前 M441 嵌入客户端与 M870 索引脚本各自写死 URL/模型/维度回退值，改地址要动两处代码。现在默认值只保留在 M120 的 `DEFAULT_EMBED_*` / `DEFAULT_RAG_*` 常量，`load_config` 统一用 `STUDYAGENT_EMBED_*`、`STUDYAGENT_RAG_*`、`STUDYAGENT_RERANK` 覆盖；M441 的 `embed_texts` 改为五项必填参数，`embedding_config(settings)` 缺任一键即抛 `EmbeddingError` 并提示在 `.env` 设置；M870 通过 `rag_settings()` 取值。`.env` 与 `.env.example` 显式列出 9 个 RAG/嵌入键。新增 2 条单测（环境变量读取、缺配置报错），测试增至 52 条。踩坑：用 `Add-Content` 追加时文件末行无换行，生成 `STUDYAGENT_TIMEOUT=180STUDYAGENT_EMBED_BASE_URL=...` 导致 `float()` 解析失败，已拆分修复；以后改 `.env` 先补末尾换行。回归：52 条单测、37/37 业务评估、15 条检索评估全绿。

16. **模型等待提示与 `/tools`（12-10）**：用户反馈输入“检查有哪些可用工具”后终端长时间没有动静。查 `logs/run.jsonl`，该轮 16:15:01 记 `turn_start`，直到 16:23:40 才出现 `llm_response`（`duration_ms=519233`、`tool_calls=[]`），随后 `E_CLAIM_UNVERIFIED` 与 `turn_end`；不是工具事件没打印，而是本地 27B 模型 8.6 分钟没有返回。M210 增加可选 `on_model_event`，在每次 `client.chat` 前后发 `start/end`；M130 用后台线程每秒刷新 `… 正在等待模型响应（Ns）`，结束清除该行；新增 `/tools` 直接打印 `registry.describe()`，不经过模型。新增 1 条单测（模型事件起止），测试增至 53 条。回归：53 条单测、37/37 业务评估、15 条检索评估全绿；`compileall` 通过。

17. **Web 界面设计（12-10）**：应“先出文档、交给其他 Agent 实现”的要求，新增 `docs/Web界面设计.md`（约 796 行），只做设计、不写代码。方案定为 FastAPI + 原生 HTML/CSS/JS（零构建、无 CDN），单页三栏 + 手机单栏；每会话独立 `AgentLoop`/`ConfirmGate`/`Database`，用 `turn_lock` 保证单轮，前端 500ms 轮询 `/state` 展示模型等待与工具状态，v1 不做 SSE/WebSocket。确认按钮必须绑定 `plan_id`（可带 `plan_hash`），要求新增 `AgentLoop.run_confirmation_turn`，审计来源固定 `ui`；并把装配函数抽到 M111 `app/assembly.py`，新增 M143–M145 与 M862/M863。同步在 `README`、`docs/需求分析与系统设计.md` 索引与 `docs/系统设计.md` 的 M141/M142 行加入链接；代码与测试数不变（53 条）。

18. **Web 界面实施（12-10）**：按 `docs/Web界面设计.md` 落 M141–M145。`app/assembly.py` 抽出 M111 纯装配，`app/main.py` 增加 `--web/--host/--port/--no-open` 并保留旧 re-export；`AgentLoop` 增加 `last_plan_id/last_plan_payload` 与 `run_confirmation_turn(plan_id, expected_hash)`，把确认从“最近一个计划”改为按卡片绑定；`WebSessionManager` 每标签页独立 loop/SQLite 连接、单轮非阻塞锁、`/state` 轮询与 transcript；FastAPI 统一 `{ok,data,meta}` 封套、`X-Session-Id` 绑定、8 KB 请求体上限、CSP/nosniff/DENY 安全头；前端为零构建原生 ES Module，含计划卡、确认弹窗、工具时间线、状态轮询、Toast 与 390 px 移动端抽屉。新增 19 条测试（接口 13、会话/并发/过期 6），总计 72 条全绿；用 Edge + CDP 实测 1366 三栏与 390 移动端闭环，确认后计划状态变“已写入”且审计 `confirm_source=ui`。两处踩坑：① `.status-bar/.banner/.badge` 自带 `display:flex/inline-flex`，`hidden` 属性被覆盖，补 `[hidden]{display:none!important}`；② 命令沙箱下 SQLite 写入会静默产生 0 字节库，Web 服务需在非沙箱的本地进程运行（`python app\main.py --web`）。

19. **Web 外观与栏宽（12-10）**：顶栏模型名后新增外观菜单（跟随系统 / 浅色 / 深色），`theme-init.js` 在样式前恢复 localStorage 选择，避免刷新闪烁；主题 token 拆为显式 `data-theme` 覆盖 + `prefers-color-scheme` 跟随。左栏右上角、右栏左上角新增收起/展开按钮，桌面折叠为 48 px 窄条并记忆状态，900–1279 只折叠左栏，手机端仍走抽屉；顺带修正 900–1279 菜单按钮误显示与右栏标题被按钮遮挡。用 Edge + CDP 验证三档主题、刷新持久化、1440/1024/390 三种宽度与折叠恢复；又去掉 `.app-shell` 的 1440px 居中上限，宽屏下左右栏直接贴住视口两侧，1920 实测无空隙、无横向滚动；Web 测试仍 19 条全绿。

20. **Web 历史与工具目录（12-10）**：应“左栏显示历史、右栏工具可点击填入、工具信息来自 JSON”的要求，实现三块：① 新增 `data/schema.sql` 的 `web_sessions` 表与 `repositories/history_repo.py`（M531），每次轮次/拒绝/重置/关闭时保存 title/preview/message_count/created_tasks/transcript_json；`GET /api/history` 返回最近对话、最近创建与学习概览，`GET /api/history/sessions/{id}` 返回详情；历史接口只读、不要求 X-Session-Id，计划操作按钮在历史弹窗中隐藏。② `POST /reset` 改为归档旧会话并返回**新 session_id**，前端写入 sessionStorage 后整体替换视图，旧对话留在历史。③ 新增 `app/web/static/data/tools.json` 与 `app/web/tools_catalog.py`（M146），后端 `/api/tools`、session_view 的工具文案统一读 JSON，并校验与 ToolRegistry 的名称/write 标志一致；前端工具卡片点击只把 prompt 填入输入框。新增 2 条 Web 测试（历史快照/重置归档、工具文案），测试由 72 增至 73；后续补 `test_history_survives_app_restart` 后总计 74 条，pytest 74/74 全绿。Edge + CDP 实测：历史列表点击打开只读详情、工具点击填入、发送后新对话归档并生成新 session、旧会话 404 但历史仍在。踩坑：历史 JSON 超长不能直接截断字符串（会产生非法 JSON），改为从最旧消息逐条丢弃。

21. **检索评估卡顿优化（12-10）**：用户反馈 `eval_retrieval.py` 多次长时间卡住。定位到嵌入服务未启动时，每次查询都会走 OpenAI SDK 默认重试（2 次）叠加本模块 2 次重试，单条可达 16 s，15 条约 4 分钟。修复：① `services/embedding_client.py` 设置 `max_retries=0`，重试只由本模块控制；② 在线检索 `material_service` 只试 1 次（`retries=0`），失败立即降级；③ `eval_retrieval.py` 新增 `--no-embed` 与 `--embed-timeout`（默认 1.0 s），第一条查询一旦返回 `fts_only` 就在本进程内跳过后续嵌入探测；④ 报告写入 `modes/embedding_skipped/embed_timeout` 并打印降级提示。实测 15 条由分钟级降到约 2 s；嵌入服务未启动时 Recall@5 92%、MRR@5 0.46（明确标注降级，不再假装达标）；嵌入可用时仍为 100%/0.92。74 条单测全绿。

22. **任务/作业 CRUD、单条确认与 Web 改版（12-10）**：用户要求补齐优先级/状态更新、作业增删改、Web 待确认按钮与左栏/概览体验。按“一次确认只允许一条、作业允许重复、软删除、删除必须‘确认删除’”实现（该“只允许一条”已由第 23 步改为“一次确认一批”，本步保留为历史）：
    - 数据：`tasks/assignments` 加 `archived_at`（assignments 另加 `updated_at`），新增 `change_audit`（before/after 快照）；`Database.init_schema` 先补列再执行 schema，旧库升级不再因 archived 索引报 `no such column`。
    - 工具：从 5 个扩到 10 个（4 个查询/计划/资料 + 6 个写：create/update/delete task/assignment）；写工具统一要求 `ApprovalHandle(plan_id="")`；更新/删除先读存在性，避免为已删除记录生成待确认项；删除类必须“确认删除”；每个写工具把变更记入 `change_audit`。
    - Agent：`pending_write` 从 create_task 扩到所有写工具，只保存第一条；确认后重放一次即清空（第 23 步改为 pending 批次）；`turn_mutations` 用于 `_verify_claim`，防止“已删除”被编造；`MANUAL_NOTICE` 明确“已执行，不要再次调用写工具”。
    - Web：session_view 增加 `pending_change`；输入栏上方待确认条按动作显示“确认创建/确认修改/确认删除”；新增学习概览详情接口与弹窗；左右栏可拖拽（200–360/280–520，localStorage），标题行高与 8px 滚动条统一，最近创建固定 4 卡内滚。
    - 测试：新增 `tests/test_crud.py`、`tests/test_agent_crud.py`，Web 测试补 pending/overview/删除短语；pytest 85/85。评估新增 TC-H1..H4，`run_eval` 统计 change_audit 并覆盖 update/delete，42/42、未确认写入 0、编造成功 0。
    - 踩坑：`offline planner` 的“已执行”摘要只识别创建，导致 H2 误报 E_NOT_APPROVED；改为按最新写工具结果汇总 update/delete。旧库迁移时 schema 的 archived 索引在补列前执行也会失败，故把补列放进 `init_schema` 最前面。

23. **一次确认批量执行（12-10）**：接用户反馈“确认后 agent 没有自动多次调用工具，且工具成功却回复没有执行”。定位到两个缺陷：① `_replay_pending_write` 只插入 `role="tool"` 结果，没有前置 `assistant.tool_calls`，DeepSeek 返回 400（日志 `logs/run.jsonl` 20:17:36）；② `E_MODEL` 分支无条件说“没有执行任何操作”，与 `update_task` 已成功矛盾。
    - 改为 **pending 批次**：同一轮所有被闸门拒绝的写工具都收集（按 name+args 去重，5 分钟 TTL），不再只保留第一条；`pending_change_view` 返回 `count/actions/summary`。
    - 确认后先补一条 `assistant.tool_calls`，再逐条执行、逐条追加 `tool` 结果，最后回灌模型总结；批次内单项失败不阻断后续。
    - `E_MODEL` 兜底检查 `turn_created/turn_mutations/_batch_results`，有写入时返回真实结果；`_verify_claim` 也会把“没有执行/未修改”等假话替换为真实结果。
    - 提示词与写工具 `E_NOT_APPROVED` 话术改为“先调用写工具登记，再展示给用户，一次确认后系统重放”，避免模型先问再调用导致确认落空。
    - 前端待确认条显示 `共 N 项变更`、逐项 summary；含删除时固定“确认删除”，多项显示“确认执行 N 项”。
    - 回归：新增批次顺序、模型失败兜底测试与 TC-H5（一次确认批量改两条）；pytest 86/86；评估 42/42。真实 DeepSeek 实测“把任务 #4 优先级改成高，把任务 #3 标记完成”一次确认后连续两次 `update_task`，模型总结两条成功，无 400。

24. **对话栏布局、滚动条与输入框对齐（12-10）**：接用户“右侧滚动条不统一、输入文字不居中、消息与输入栏左右留空不一致”的反馈，先测量再改：
    - 滚动条：`.chat-main` 有 `overflow-y:auto` 但不在统一滚动条选择器内，长对话显示 15 px 原生滚动条；加入统一列表后与左右栏一致，并保留 `scrollbar-gutter: stable`。
    - 左右对齐：原先 composer 在 `.chat-main` 外，消息列表在滚动容器内，滚动条出现时右边差 15 px。改为 `chat-main` 唯一滚动容器，内部 `chat-scroll` + `chat-dock`；`chat-dock` 用 sticky 固定在底部，待确认条、状态条、输入栏、输入提示全部移入 dock，与消息列表共享同一内容宽度。
    - 输入框：textarea 高度 38.02、发送按钮 43.56，flex-end 导致文字偏下。统一为 40 px 高（textarea 上下 padding 8、按钮 padding-block 0），实测两者 top/bottom 完全一致。
    - 自动滚动：布局改动后 headless 下连续追加消息会停在半途，原因是 CSS smooth 与连续 `scrollTop` 赋值互相打断；`scrollToBottom` 改为临时 `scroll-behavior:auto` 立即到底，恢复后再交还 CSS smooth。
    - 验证：Edge + CDP 1440×700（有滚动条）实测 list/composer 均为 x=275 / right=1035，textarea 与发送按钮均 40 px；390×844 下均为 x=14 / right=376；待确认条/输入栏同宽，sticky dock 正常。pytest 86/86、run_eval 42/42 未回归。

25. **左栏滚动条、栏按钮与刷新动画（12-12）**：按任务.md 的三项 UI 要求收尾：
    - 左栏滚动条：`.sidebar { direction: rtl; }` 让滚动条落到左侧，`.sidebar > * { direction: ltr; }` 恢复内容方向；共用 thin 滚动条规则，并补上 `@media (prefers-color-scheme: dark)` 中缺失的 `--scrollbar-thumb/--scrollbar-thumb-hover`，避免深色主题下出现浅色原生滚动条。
    - 收起按钮：从 28×28 角落方块改为贴边竖向把手（展开态 18×44，左栏右侧、右栏左侧），收起后改为 48px 窄条中央的 30×30 圆角方块；hover 位移、focus 轮廓、手机端隐藏均保留。
    - 历史刷新：按钮内 `refresh-glyph` 包一层动画；点击后 `is-refreshing` 旋转/禁用/aria-busy，成功短暂显示绿色 ✓ 回弹 1.2s，失败红色抖动；最短旋转 260ms，成功不弹 toast，自动刷新不播放动画。
    - 验证：Edge + CDP 1440×700 实测 sidebar 计算 direction=rtl、滚动条在左侧；toggle 展开 18×44、收起 30×30 居中；刷新点击后 is-refreshing→is-done→恢复；390×844 两个 toggle display:none；pytest 86/86、run_eval 42/42 未回归。

26. **面板完全收起与模型选择（12-12）**：按任务.md 第二轮要求实现两项功能：
    - 面板收起：原先左右栏收起后保留 48px 窄条；改为对应 grid 列直接变 0、面板 display:none，主区铺满。新增两个 fixed 悬浮恢复按钮（22×48，屏幕左右边缘垂直居中，方向与收起按钮相反，不占布局宽度），由 syncPanelButtons 控制 hidden；展开态仍用原贴边把手。手机端不显示悬浮按钮。
    - 模型选择：M120 新增 default_model，读取 STUDYAGENT_DEFAULT_MODEL，保留 STUDYAGENT_MODEL 作为旧配置覆盖；M220 新增 OpenAIClient.list_models 与 list_provider_models；AgentLoop.set_model 只改运行时 client.name。
    - CLI：新增 /model 列出服务商模型、/model <id> 切换；Web：顶栏模型名改为下拉框，GET /api/models 取服务商列表（8s 超时、失败回退当前模型），POST /api/sessions/{sid}/model 校验列表并切换，忙碌时返回 E_BUSY；模型选择为会话级，不写库。
    - 验证：pytest 88 passed；Edge/CDP 1440×700 实测左右都收起后 grid 为 0px 1440px 0px，主区 x=0、宽 1440；1024×768 左栏收起后 grid 为 0px 1024px，右栏按钮不显示；在线下拉展示 deepseek-flash/deepseek-v4-pro，切换到 v4 后会话 model 同步；离线下拉只列当前模型且禁用；CLI /model 与切换均实测。

27. **响应式断点统一与模型下拉修正（12-12）**：针对验收反馈修复三处交互：
    - 桌面断点统一为 1280 px：< 1280 时左右栏同时进入抽屉模式（菜单/信息按钮打开），不再出现“右侧先变、左侧后变”；≥ 1280 才显示三栏、拖拽条与收起把手。
    - 收起后的悬浮恢复按钮从屏幕垂直中部移到顶部；22×44，与展开态把手同高，y=14；收起时主区顶栏左右各加 34 px 内边距，避免与日期/连接状态重叠。
    - 模型下拉不再要求模型数 > 1：服务商只返回一个模型时也可展开查看；只有会话未就绪或正在跑一轮时才禁用。
    - 验证：Edge/CDP 1440×700 两侧收起后 grid 0/1440/0，按钮 y=14、高 44，header padding 34；1024×768 左右栏均 position:fixed、侧栏按钮隐藏、菜单/信息按钮显示，左右抽屉均可打开；离线单个模型下拉 disabled=false；pytest 88 passed。

28. **模型下拉视觉统一（12-12）**：原生 select 的下拉列表无法与外观菜单统一，且右侧箭头贴边。改为自定义 picker：
    - 顶栏是 32 px 高的 trigger（文本 + 自绘 caret，左右各 10/11 px 内边距），不再有原生箭头贴边问题；
    - 下拉面板复用外观菜单的 surface/line/radius/shadow，标题“服务商模型”，选项 36 px 高、选中项强调色 + ✓；
    - 单模型也能展开；点击外部、Escape、选择后关闭；指针展开不抢焦点，键盘 Enter/Space 展开才聚焦当前项；
29. **附件上传与模型能力表（12-12）**：按“文本 5 / 图片 10、全文不截断、逐文件确认、缓存长期保留、能力表 + 极小探测”的方案实现：
    - 新增 agent/capabilities.py（能力表 JSON + 探测）、agent/attachments.py（多模态 content）、services/attachment_service.py（校验/提取/缓存/限额）、agent/llm_client.py 的 probe_capability；AgentLoop.run_turn(attachments=[]) 把文本包成 data 标签、图片转 image_url。
    - 附件存储全部在 data/attachments/：originals/extracted/images/.tmp；SQLite attachment_files(sha256 唯一) + session_attachments，同一文件不重复提取；缓存不自动清理。
    - Web：上传/删除/预览/下载/capability 接口；回形针 + 附件条 + 图片缩略图 + 逐文件大文本弹窗；attachment-tray 与 composer/message-list 同为 760 px，实测左右边界 275/1035 完全一致；切换模型后重新检测图片能力。预览/下载用 session token 查询参数，解决 img 不能带自定义头。
    - CLI：/attach、/attachments、/clear-attachments、/caps；文本逐文件提示字符数并 [y/N]，图片只打印文件名；修过一次 /attachments 被 /attach 前缀抢先匹配的问题。
    - 回归：新增 7 条附件测试，pytest 95 passed；DOCX 表格、缓存去重、全文 2000 字不截断、文本/图片限额、409 大文本确认、离线图片 sendable=false、能力探测持久化与失效均有断言。
    - 依赖：python-multipart、pypdf、python-docx；uv.lock 已更新。

30. **静态资源缓存与 Ctrl+V 附件（12-12）**：接用户“Web 上传直接失败、Network 无请求、换浏览器正常”的反馈，定位为浏览器新旧静态资源混用。
    - 根因：app.js 已是新版，但 api.js 来自 memory cache 的旧版，没有 api.uploadAttachment；调用抛 TypeError 后被 uploadFiles 的 catch 吞成“上传附件失败”，所以既没有 POST，也没有控制台异常。
    - 修复：M141 中间件对 / 以及 /static/*.js|.mjs|.css|.html 统一设置 Cache-Control: no-cache, must-revalidate，浏览器每次使用前校验；文件未变仍 304，避免不同模块版本错配。
    - 新增 Ctrl+V：绑定 composer 的 paste；只拦截 clipboardData.items/files 中的图片/文件，纯文本保持默认粘贴；剪贴板图片无文件名时生成 paste-时间.png；复用 uploadFiles、附件条、大小/数量/能力校验；上传/模型忙碌时进入 pasteQueue，结束后自动上传。
    - 回归：新增 1 条静态资源缓存头测试，pytest 96 passed；Edge/CDP 实测粘贴 PNG、txt 文件均产生 POST 200 和 chip，纯文本 paste 的 defaultPrevented=false。

## 3. 关键决策与理由

| 决策 | 理由 |
| --- | --- |
| 确认判定表放 `safety/confirmation.py`（而非设计初稿的 M620） | 判定结果直接触发 `ApprovalHandle` 签发；跨包会让 M610 反向依赖 M620，破坏 ADP |
| `draft_study_plan` 新增 `exclude_weekdays` | "周六没空"是真实约束，交给模型换算日期易错；参数化后可确定性测试（TC-B3） |
| 手动写入也写审计（`manual-<uuid>`） | 否则手动创建成为审计盲区，"每条 task 可追溯"不成立；此缺陷由评估用例发现 |
| 离线模式内置规则模型 `eval/fake_llm.py` | 评测必须可复现且不烧 Token；真实模型只影响"措辞"，安全边界在结构层 |
| 幂等检查前置于凭证校验 | 部分成功（PARTIAL/CONSUMED）后模型重试同一条目应返回首次结果，而不是报错 |
| 工具层永不抛异常，统一封套 | 模型看到的是结构化错误，能自行改参数；异常上抛会中断整轮 |
| 文档拆分但章节号、图号不重排 | 报告、README、旧文档已有 20 余处“见 3.1/图4”引用；重排会制造一批隐蔽死链，收益只是编号好看 |
| RAG 独立成文，只留第 11 章摘要 | 方案含建库、降级、评估三套细节，塞进设计文档会让主线失焦；工具契约不变，故设计只需说明接缝 |
| 先定 RAG 方案、再实现 | 先把工具契约、降级与 Recall 基线定清楚，再动检索实现；否则无法判断改动是退步还是进步 |
| 检索阈值分层 | nomic 对无关中文问题也常给 0.65–0.71，单一 0.35 会把“红烧肉”召回；词面命中直接保留，只有纯向量命中才需 0.73 |
| 模型切换只改运行时、不写 .env | .env 是部署默认值；按会话切换避免多标签互相影响，失败也不会留下半改配置 |
| 模型列表失败回退当前模型 | /v1/models 是可选能力，不能阻塞首屏；切换时再按列表严格校验，列表不可用则只允许当前模型 |
| 附件全文不截断、逐文件确认 | 用户明确要求保留全文；截断会让模型“看起来读了但漏了”；把选择权交给用户，后端用 ack_ids 防绕过 |
| 附件缓存用 SHA-256 内容寻址 | 同一课件换文件名/跨会话上传很常见；按内容去重才能避免重复解析，且路径不可被文件名控制 |
| 能力未知才探测，失败不写 false | 网络抖动/限流不是“模型不支持”；只有明确 4xx/真实不支持才降为 false，避免误伤模型切换 |
| 图片不支持时保存但不发送 | 用户上传的图片仍有价值；切换模型后可继续用，静默丢失或强行发送都不对 |
| 补中文双字词 LIKE 通道 | FTS5 trigram 对 2 字词无效，而“导数/握手/引用”恰是高频查询；双字词通道成本低且可参数化 |
| `<data>` 属性做 HTML 转义 | section 含 `>` 会截断标签，既让模型看到残片，也留下属性注入面；转义后正文与出处都稳定 |
| 工具状态用可选回调，默认 `None` | 展示层只关心“调用谁、成功/失败”；编排层不依赖 CLI，评估与单测不会被状态输出污染 |
| 历史快照只读、reset 新建 session | 复用旧 session_id 会覆盖历史或让旧计划继续可确认；新建 session 让“当前”与“历史”边界清晰，旧计划在归档前被拒绝 |
| 工具文案放 JSON，后端启动校验 | 前端不再写死名称/说明；JSON 与 ToolRegistry 不一致时启动即失败，避免展示的工具实际不可调用 |
| 检索查询只试一次、评估自动降级 | 在线查询卡住会拖垮整轮对话；失败后应快速退到 FTS/双字词，而不是用重试掩盖服务不可用 |
| 一次确认对应一批已展示指令 | 用户明确要求：Agent 可一次返回多条指令，但确认前必须全部列出并绑定到 pending 批次；确认后逐条执行，每条只改一条实体。既避免 demo 的全局确认开关，也支持批量操作 |
| 删除必须“确认删除” | 删除不可逆（即使软删除），单独短语把误触/含糊确认挡在闸门外；Web 按钮固定文案，避免每轮造词 |
| 作业允许重复、删除用软删除 | 同名作业在真实课程里常见，不能套 task 的去重唯一键；软删除保留审计与误删恢复能力 |
| 工具从 5 个扩到 10 个 | 用户要完整 CRUD；查询与写分离，写工具逐个确认，仍保持单向依赖与单一注册点 |

## 4. AI 产出的人工复核点

- 6 张图逐张目检并手工微调（生命线间距、ER 关系线、状态机节点位置）。
- 评估用例的期望值（工具集、创建条数范围、关键词）逐条确认，避免"用实现倒推用例"。
- README 中的命令全部实跑过：pytest 96 passed、run_eval.py 42/42、eval_retrieval.py 嵌入可用时 Recall@5 100%、不可用时 92% 快速降级、--demo --offline 退出码 0。
- 附件 UI 用 Edge/CDP 实测：上传 txt/长文本/图片、逐文件确认、图片缩略图、发送后消息保留附件、输入栏与消息区同宽；CLI 实测 /attach 的 y/N 与 /attachments。

## 5. 环境与已知限制

- 运行环境：Windows + Python 3.12.11（`.venv`），依赖 `openai>=1.40`、`python-dotenv`、`pytest`。
- 在线模型链路已用本地 llama.cpp + 27B 量化模型实测（非 OpenAI 托管服务）：四轮多步任务跑通，单轮 20–30 s、确认轮约 50 s。严格模板导致的"system 必须在最前"缺陷已修复并回归，详见 `docs/真实模型测试记录.md`。
- RAG 已实现：4 篇样例资料 / 27 chunks，向量 + FTS5 + 双字词三路召回；15 条检索评估 Recall@5 100%、MRR@5 0.92。嵌入服务不可用或无索引时自动降级为 FTS5-only / 关键词扫描。
- 新增依赖 `sqlite-vec`（0.1.9）；Windows 上若扩展加载失败，向量通道自动关闭，不影响关键词通道与业务功能。
- 离线规则模型仍是 42 条评估的基准：它覆盖工具选择、多步编排、资料引用与 CRUD 确认，真实模型只影响措辞，安全判定由结构层（闸门/参数校验/审计）兜底。
- Windows 控制台默认 GBK，直接运行时中文可能显示为乱码；加 `PYTHONIOENCODING=utf-8` 或 `chcp 65001` 即可，日志文件本身是 UTF-8。
- `safety/confirmation.py` 的 `reject()` 里原有一行对 `PlanDraft` 写入不存在的 `note` 字段（无害但多余），收尾时已删除并回归测试。

## 6. 可复现命令

```powershell
.\.venv\Scripts\python.exe scripts\init_db.py --force
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe scripts\run_eval.py --write-docs
.\.venv\Scripts\python.exe scripts\index_materials.py --rebuild
.\.venv\Scripts\python.exe scripts\eval_retrieval.py
.\.venv\Scripts\python.exe app\main.py --demo --offline
```