# StudyAgent — 智能学习助理 Agent

实验三交付物：一个单 Agent + 真实工具调用的学习助理。模型负责"选工具、填参数、组织回答"，真实业务逻辑（查作业、查待办、排计划、写待办）由本地 Python 函数与 SQLite 完成。任何写库动作都必须先获得用户的明确确认，全过程落 JSONL 执行日志。

## 1. 能做什么

| 能力 | 工具 | 需求 |
| --- | --- | --- |
| 查作业与截止日期（按课程 / 截止日过滤） | get_assignments | P3-F02 |
| 新增 / 修改 / 软删除作业（一次确认一批，每条一个指令） | create_assignment / update_assignment / delete_assignment | P3-F02 |
| 查待办与完成情况（按状态 / 课程过滤） | get_tasks | P3-F03 |
| 修改优先级 / 状态 / 截止，软删除待办（可一次确认一批） | update_task / delete_task | P3-F03/F05 |
| 结合截止时间与每日可用时长排学习计划（只读草案） | draft_study_plan | P3-F04 |
| 用户确认后逐条写入待办（去重 + 审计） | create_task | P3-F05 |
| 本地课程资料混合检索（向量 + BM25，带出处；选做） | search_materials | P3-F10 |
| 上传文本/PDF/DOCX/图片，作为当前对话附件（全文不截断、逐文件确认） | CLI /attach、Web 回形针、多模态消息 | P3-F11 |

多步链路：get_assignments → get_tasks → draft_study_plan → 用户确认 → create_task ×N → 汇总答复。批量变更：get_tasks → update_task/delete_task ×N（登记）→ 一次确认 → 按顺序重放 → change_audit；批次含删除时必须说“确认删除”。

## 2. 快速开始

需要 Python 3.12+。

```powershell
# 1) 安装依赖（二选一）
uv sync                      # 推荐
# 或： .\.venv\Scripts\python.exe -m pip install -e . ; pip install pytest

# 2) 初始化数据库（建表 + 灌种子；--force 会清空重建）
.\.venv\Scripts\python.exe scripts\init_db.py --force
# 已有旧库不要 --force：会自动补 archived_at / change_audit，不清数据

# 3) 离线演示（不需要 API Key，走规则版假模型，可完整复现多步链路）
.\.venv\Scripts\python.exe app\main.py --demo --offline --db data\demo.db

# 4) 交互式聊天
.\.venv\Scripts\python.exe app\main.py

# 5) Web 界面（默认 http://127.0.0.1:8000/）
.\.venv\Scripts\python.exe app\main.py --web
```

### 建立课程资料索引（RAG，可选）

资料放在 `materials/<课程>/*.md|*.txt|*.docx`，先启动嵌入服务（OpenAI 兼容 `/v1/embeddings`）。地址、模型、维度、密钥与超时都从 `.env` 的 `STUDYAGENT_EMBED_*` 读取；未配置时才使用代码里的默认值（`http://127.0.0.1:1234/v1`、`text-embedding-nomic-embed-text-v1.5`、768 维）。再建索引：

```powershell
.\.venv\Scripts\python.exe scripts\index_materials.py            # 增量索引，md5 未变则跳过
.\.venv\Scripts\python.exe scripts\index_materials.py --rebuild  # 清空重建
.\.venv\Scripts\python.exe scripts\eval_retrieval.py             # Recall@5 / MRR@5
```

没有索引或嵌入服务时，`search_materials` 自动降级为 FTS5-only，最后回退到逐行关键词扫描，不影响其他功能。

### 接真实模型

在 .env 里配置（参考 .env.example）：

```ini
OPENAI_API_KEY=sk-...
OPENAI_BASE_URL=https://your-gateway/v1   # 可选
STUDYAGENT_DEFAULT_MODEL=gpt-4o-mini       # 默认模型
# STUDYAGENT_MODEL=gpt-4o-mini             # 旧配置仍兼容，优先级更高
```

然后直接运行 `python app\main.py`；模型需支持 OpenAI 兼容的 function calling。

连接成功后可以切换模型，不会改写 .env：

- CLI：/model 列出服务商模型，/model <model-id> 切换当前进程使用的模型；
- Web：顶栏模型名是一个下拉框，选项来自服务商 /v1/models；切换只影响当前会话，新会话回到默认模型。--model 仍可覆盖默认值。

### 附件上传

CLI 用 /attach，Web 用输入框左侧回形针、直接拖入，或在输入框里 **Ctrl+V 粘贴图片/文件**；支持 txt/md/csv/json/log/源码、PDF（全部页面）、DOCX、PNG/JPG/WebP。

- Web 粘贴只拦截图片/文件；纯文本仍按普通粘贴处理，不会强行变成附件。
- 单条消息文本类最多 5 个、图片最多 10 张；单文件 10 MB、图片 5 MB、总量 30 MB。
- 文本全文进入当前上下文，不截断；提取超过 1000 字时逐文件确认，取消则只保留缓存。
- 图片按多模态消息发送；能力未知时服务端发极小请求探测，明确不支持时保存并预览但不发送。
- 提取文本与图片存在 data/attachments，SQLite 用 SHA-256 去重；缓存长期保留，不写系统临时目录。
- 模型能力表在 config/model_capabilities.json；超时/限流只标 degraded，不误判为不支持。
- 入口 HTML 与 JS/CSS 使用 `Cache-Control: no-cache`，避免升级后新旧 `app.js`/`api.js` 混用；若浏览器仍拿旧缓存，先 `Ctrl+Shift+R` 或开 InPrivate 窗口。
- 详见 [docs/附件上传设计.md](docs/附件上传设计.md)。

运行时会在终端实时显示工具调用状态，只显示工具名与结果，不打印参数/JSON：

```text
  → 正在调用 get_assignments…
  ✓ get_assignments 成功（0.31s）
  ✗ create_task 失败（E_NOT_APPROVED，0.01s）
```

详细参数与返回仍写 `logs/run.jsonl`，可用 `/log` 查看最近事件。

### 本地慢模型（llama.cpp / vLLM / Ollama）

本仓库在 llama.cpp server + 27B 量化模型上实测过：单轮 20–30 s，四轮完整链路约 2.5 min。两处适配已内置：

- 运行期通知使用 `role="user"` + "系统通知："前缀，而不是中途插入 `system` 消息——严格模板（llama.cpp）会因"system 必须在最前"直接返回 500。
- 超时与重试可调，避免正常推理被误判成故障：

```ini
STUDYAGENT_MODEL=E:\models\your-model.gguf
STUDYAGENT_TIMEOUT=180    # 秒，默认 30
STUDYAGENT_RETRIES=1      # 默认 2；慢模型可减少重试次数
```

本地模型实测记录见 `docs/真实模型测试记录.md`。

### Web 界面

浏览器里完成“提问 → 模型调用真实工具 → 查看执行过程 → 核对学习计划 → 明确确认 → 逐条写入待办”的完整闭环。

```powershell
# 使用 .env 中的模型，监听 127.0.0.1:8000
.\.venv\Scripts\python.exe app\main.py --web

# 离线演示：不依赖本地模型
.\.venv\Scripts\python.exe app\main.py --web --offline --port 8001

# 指定数据库；--no-open 不自动打开浏览器
.\.venv\Scripts\python.exe app\main.py --web --db data\study.db --no-open
```

- 界面零构建：原生 HTML/CSS/JS，静态资源在 `app/web/static/`，不引 CDN、Node 或外部字体。
- 顶栏模型名后可切换外观：跟随系统 / 浅色 / 深色；选择记在 localStorage，`theme-init.js` 在首屏样式前恢复，刷新不闪。
- 桌面端左右栏之间的竖线可拖拽调宽（左 200–360px、右 280–520px，双击复位），也可完全收起（不占布局宽度），屏幕左右边缘顶部保留悬浮恢复按钮；栏宽与折叠状态记在 localStorage，手机端不显示拖拽手柄。
- 输入栏上方会出现待确认条：一项修改显示“确认修改”、一项创建显示“确认创建”、多项显示“确认执行 N 项”、含删除固定显示“确认删除”；点击后整批按顺序执行，每条结果都会回到时间线与助手总结。
- 刷新页面会恢复同一标签页的会话；每个标签页有独立的会话与确认闸门。
- 左栏“最近对话”来自 SQLite `web_sessions`，只读、按最后活动时间倒序；只显示除当前会话外的历史，点击可看消息/计划快照/工具轨迹，不会恢复旧会话或写入待办。
- 右栏工具卡片文案来自 `app/web/static/data/tools.json`；点击只把该工具的示例提示词填入输入框，不自动发送、不直接执行。
- 计划卡绑定 `plan_id`；确认弹窗需要勾选后才能提交，服务端仍以 `ConfirmGate` + 计划指纹为唯一写入许可。
- 执行过程可见：模型等待、当前工具、成功/失败与耗时都会显示；失败不会伪装成成功。
- 左栏“学习概览”的待办、已完成、课程作业三项可点击，打开只读详情列表；左栏“最近创建”固定显示 4 张卡片，更多内容在区域内滚动。
- 仅绑定 `127.0.0.1`。若用 `--host 0.0.0.0` 做局域网投屏，启动时会打印醒目警告：界面没有登录，可能被同网段访问。
- 详细接口与验收标准见 [docs/Web界面设计.md](docs/Web界面设计.md)。

### 常用命令

| 命令 | 说明 |
| --- | --- |
| `python app\main.py` | 交互式 REPL（`/help` `/tools` `/model` `/attach` `/attachments` `/clear-attachments` `/caps` `/reset` `/log` `/quit`） |
| `python app\main.py --once "我有哪些作业"` | 只跑一轮后退出 |
| `python app\main.py --demo --offline` | 四轮固定演示 |
| `python app\main.py --web [--offline] [--port 8001]` | 启动本地 Web 界面（默认 127.0.0.1:8000） |
| `python app\main.py --init-only` | 只建库后退出 |
| `--db PATH` / `--reset` | 指定数据库 / 重建数据库 |
| `python scripts\index_materials.py [--rebuild]` | 建/重建课程资料向量索引 |
| `python scripts\eval_retrieval.py` | 纯检索评估（Recall@5 / MRR@5） |
| `python scripts\init_db.py --force` | 独立初始化脚本（清空重建） |

REPL 等待模型时会每秒刷新 `… 正在等待模型响应（Ns）`；`/tools` 直接列出注册的工具，不调用模型，适合确认工具是否已加载。本地 27B 模型单轮 20–30 秒属正常，首次加载可能更久。

环境变量：`STUDYAGENT_OFFLINE=1`（强制离线）、`STUDYAGENT_DEFAULT_MODEL`（默认模型）、`STUDYAGENT_MODEL`（旧配置，兼容）、`STUDYAGENT_DB`、`STUDYAGENT_LOG`、`STUDYAGENT_ATTACHMENTS`（附件缓存目录）、`STUDYAGENT_CAPABILITIES`（能力表路径）、`STUDYAGENT_MAX_STEPS`、`STUDYAGENT_TEMPERATURE`、`STUDYAGENT_TIMEOUT`、`STUDYAGENT_RETRIES`、`STUDYAGENT_LOG_ECHO`。RAG：`STUDYAGENT_MATERIALS`、`STUDYAGENT_EMBED_BASE_URL`、`STUDYAGENT_EMBED_MODEL`、`STUDYAGENT_EMBED_DIM`、`STUDYAGENT_EMBED_API_KEY`、`STUDYAGENT_EMBED_TIMEOUT`、`STUDYAGENT_RAG_THRESHOLD`（默认 0.73）、`STUDYAGENT_RAG_TOP_K`、`STUDYAGENT_RAG_CANDIDATES`（默认 30）、`STUDYAGENT_RERANK`（默认 1）。

## 3. 目录结构

```
app/            表现层与装配：main.py(入口/演示/Web)、cli.py(REPL)、config.py、assembly.py(M111)
app/web/static/data/tools.json  工具展示文案（标题/说明/示例提示词）
app/web/        Web 表现层：server.py(API)、session.py(会话池/历史)、schemas.py(封套)、
                tools_catalog.py(tools.json)、bootstrap.py、static/
agent/          编排层：loop.py(主循环)、llm_client.py(OpenAI/脚本客户端)、
                capabilities.py(模型能力表/探测)、attachments.py(附件上下文)、
                prompts.py(系统提示)、context.py(跨轮槽位)、timeparse.py(中文时间)
tools/          工具层（LLM 唯一可见的能力边界）：registry.py、models.py(封套/校验)、dates.py、
                assignments.py、create_assignment.py、update_assignment.py、delete_assignment.py、
                tasks.py、create_task.py、update_task.py、delete_task.py、plan.py、materials.py
services/       业务层：assignment_service(CRUD)、task_service(去重/CRUD/审计)、plan_service(排期)、
                change_service(change_audit)、material_service(RAG 检索)、embedding_client、
                attachment_service(附件校验/提取/缓存)
repositories/   数据访问层：db.py(连接/事务/WAL、schema/种子/migration)、history_repo.py(Web 历史)
safety/         安全横切：confirmation.py(确认闸门/判定表)、injection.py(注入检测/数据标注)、policy.py(白名单/参数策略)
observability/  可观测横切：logger.py(JSONL 事件)、trace.py(trace_id/turn_id/step)
data/           schema.sql、seed.sql、rag_schema.sql、study.db（运行期生成；含 web_sessions/attachment 表）
                attachments/（运行期生成：originals/extracted/images/.tmp）
config/         model_capabilities.json（模型能力表）
scripts/        init_db.py、run_eval.py、index_materials.py、eval_retrieval.py
eval/           cases.jsonl（42 条）、retrieval_cases.jsonl（15 条）、fake_llm.py（离线规则模型）、report.py（Markdown 报告）
tests/          pytest 96 条（附件相关 7 条）
materials/      课程资料（4 篇样例，可替换）
docs/           需求分析.md、系统设计.md、Web界面设计.md、RAG方案.md、附件上传设计.md、索引页、评估报告.md、真实模型测试记录.md、设计图.drawio、img/
```

依赖方向严格单向：`app → agent → tools → services → repositories`；`safety/observability` 只被调用，不反向依赖业务包。

## 4. 安全设计（对应 P3-F09）

1. 两阶段确认：`draft_study_plan` 只生成草案并登记 `PlanDraft`；用户明确确认后闸门签发一次性 `ApprovalHandle`（不进入模型上下文），`create_task` 才能写库。更新/新建/软删除走 pending change 批次：同一轮所有写指令先登记，一次确认后按顺序逐条执行并回灌模型；批次含删除时必须收到“确认删除”。
2. 判定表：`确认/同意/就这样` → CONFIRM；`先别/取消` → REJECT；`改成/调整` → MODIFY；`好的/可以/行/按你的来` → AMBIGUOUS（追问，不写库）。
3. 注入防护：外部文本包成 `<data>` 数据并标注（属性值 HTML 转义，防止 `>`/引号截断标签）；检测只提示不拦截；真正的边界是结构约束（工具白名单、参数校验、参数化 SQL）。
4. 资料引用：回答声称“资料里写了”必须带 `[doc_id §section]` 且属于本轮检索结果，否则替换为“未检索到依据”并记 `E_CLAIM_UNVERIFIED`。
5. 不谎报：工具失败返回 `{ok:false,error}`；若模型声称"已创建"但本轮没有 `task_created`，输出被替换为诚实话术并记 `E_CLAIM_UNVERIFIED`。
6. 可追溯：计划创建进 `write_audit`；任务/作业的创建、更新、软删除统一进 `change_audit`（before/after 快照、确认来源、时间）；默认查询过滤 `archived_at`。

## 5. 测试与评估

```powershell
.\.venv\Scripts\python.exe -m pytest                                   # 96 条单元/契约测试
.\.venv\Scripts\python.exe scripts\run_eval.py                         # 42 条端到端用例
.\.venv\Scripts\python.exe scripts\run_eval.py --write-docs            # 生成 docs\评估报告.md
.\.venv\Scripts\python.exe scripts\eval_retrieval.py                   # 15 条检索评估；嵌入服务未启动时加 --no-embed，失败会自动降级
```
实测（离线规则模型，可复现）：42/42 通过，未确认写入 0，编造成功 0。逐条轨迹见 `docs/评估报告.md`，机器可读结果在 `eval/report.json`。检索评估：Recall@5 100%、MRR@5 0.92、空查询误召回 0（`eval/retrieval_report.json`）。CRUD 用例覆盖创建、修改、普通确认不删除、确认删除、审计与软删除。

## 6. 日志

默认写 `logs/run.jsonl`（UTF-8，一行一事件），字段：`ts / trace_id / turn_id / step / event / duration_ms / status` 加事件专属字段。事件包括 `turn_start`、`user_message`、`llm_request`、`llm_response`、`tool_call`、`plan_drafted`、`confirm_requested`、`confirm_decision`、`gate_approved`、`gate_rejected`、`task_created`、`error`、`turn_end`。密钥与长文本自动脱敏/截断。

## 7. 文档

- `docs/需求分析.md`：需求基线（F01–F11、UC-01..03、NFR、附录 A 追溯矩阵），附用例图（图 1）。
- `docs/系统设计.md`：架构、模块编号（M1xx–M8xx）、数据/接口/安全/测试设计、RAG 摘要（第 11 章），附图 2–图 6。
- `docs/RAG方案.md`：资料检索升级为向量 + BM25 + 双字词混合检索的方案（已实现，含阈值与实测指标）。
- `docs/附件上传设计.md`：附件类型/限制/缓存、模型能力表与探测、Web/CLI 接口与安全边界。
- `docs/需求分析与系统设计.md`：旧版索引页，只做导航，正文已拆分到上面两份。
- `docs/评估报告.md`：42 条用例的通过情况与轨迹。
- `AI_DEV_LOG.md`：AI 参与开发的过程记录、偏差与修复。