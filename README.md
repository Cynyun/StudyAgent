# StudyAgent — 智能学习助理 Agent

实验三交付物：一个单 Agent + 真实工具调用的学习助理。模型负责"选工具、填参数、组织回答"，真实业务逻辑（查作业、查待办、排计划、写待办）由本地 Python 函数与 SQLite 完成。任何写库动作都必须先获得用户的明确确认，全过程落 JSONL 执行日志。

## 1. 能做什么

| 能力 | 工具 | 需求 |
| --- | --- | --- |
| 查作业与截止日期（按课程 / 截止日过滤） | get_assignments | P3-F02 |
| 查待办与完成情况（按状态 / 课程过滤） | get_tasks | P3-F03 |
| 结合截止时间与每日可用时长排学习计划（只读草案） | draft_study_plan | P3-F04 |
| 用户确认后逐条写入待办（去重 + 审计） | create_task | P3-F05 |
| 本地课程资料关键词检索（选做） | search_materials | P3-F10 |

多步链路：get_assignments → get_tasks → draft_study_plan → 用户确认 → create_task ×N → 汇总答复。

## 2. 快速开始

需要 Python 3.12+。

```powershell
# 1) 安装依赖（二选一）
uv sync                      # 推荐
# 或： .\.venv\Scripts\python.exe -m pip install -e . ; pip install pytest

# 2) 初始化数据库（建表 + 灌种子；--force 会清空重建）
.\.venv\Scripts\python.exe scripts\init_db.py --force

# 3) 离线演示（不需要 API Key，走规则版假模型，可完整复现多步链路）
.\.venv\Scripts\python.exe app\main.py --demo --offline --db data\demo.db

# 4) 交互式聊天
.\.venv\Scripts\python.exe app\main.py
```

### 接真实模型

在 .env 里配置（参考 .env.example）：

```ini
OPENAI_API_KEY=sk-...
OPENAI_BASE_URL=https://your-gateway/v1   # 可选
STUDYAGENT_MODEL=gpt-4o-mini
```

然后直接运行 `python app\main.py`；模型需支持 OpenAI 兼容的 function calling。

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

### 常用命令

| 命令 | 说明 |
| --- | --- |
| `python app\main.py` | 交互式 REPL（`/help` `/reset` `/log` `/quit`） |
| `python app\main.py --once "我有哪些作业"` | 只跑一轮后退出 |
| `python app\main.py --demo --offline` | 四轮固定演示 |
| `python app\main.py --init-only` | 只建库后退出 |
| `--db PATH` / `--reset` | 指定数据库 / 重建数据库 |
| `python scripts\init_db.py --force` | 独立初始化脚本（清空重建） |

环境变量：`STUDYAGENT_OFFLINE=1`（强制离线）、`STUDYAGENT_MODEL`、`STUDYAGENT_DB`、`STUDYAGENT_LOG`、`STUDYAGENT_MAX_STEPS`、`STUDYAGENT_TEMPERATURE`、`STUDYAGENT_TIMEOUT`、`STUDYAGENT_RETRIES`、`STUDYAGENT_LOG_ECHO`。

## 3. 目录结构

```
app/            表现层与装配：main.py(入口/演示)、cli.py(REPL)、config.py
agent/          编排层：loop.py(主循环)、llm_client.py(OpenAI/脚本客户端)、
                prompts.py(系统提示)、context.py(跨轮槽位)、timeparse.py(中文时间)
tools/          工具层（LLM 唯一可见的能力边界）：registry.py、models.py(封套/校验)、
                assignments.py、tasks.py、create_task.py、plan.py、materials.py
services/       业务层：assignment_service、task_service(去重/审计)、plan_service(排期)、material_service
repositories/   数据访问层：db.py(连接/事务/WAL)、assignment_repo.py、task_repo.py
safety/         安全横切：confirmation.py(确认闸门/判定表)、injection.py(注入检测/数据标注)、policy.py(白名单/参数策略)
observability/  可观测横切：logger.py(JSONL 事件)、trace.py(trace_id/turn_id/step)
data/           schema.sql、seed.sql、study.db（运行期生成）
scripts/        init_db.py、run_eval.py
eval/           cases.jsonl（25 条）、fake_llm.py（离线规则模型）、report.py（Markdown 报告）
tests/          pytest 39 条
docs/           需求分析与系统设计.md、评估报告.md、真实模型测试记录.md、设计图.drawio、img/
```

依赖方向严格单向：`app → agent → tools → services → repositories`；`safety/observability` 只被调用，不反向依赖业务包。

## 4. 安全设计（对应 P3-F09）

1. 两阶段确认：`draft_study_plan` 只生成草案并登记 `PlanDraft`；用户明确确认后闸门签发一次性 `ApprovalHandle`（不进入模型上下文），`create_task` 才能写库。
2. 判定表：`确认/同意/就这样` → CONFIRM；`先别/取消` → REJECT；`改成/调整` → MODIFY；`好的/可以/行/按你的来` → AMBIGUOUS（追问，不写库）。
3. 注入防护：外部文本包成 `<data>` 数据并标注；检测只提示不拦截；真正的边界是结构约束（工具白名单、参数校验、参数化 SQL）。
4. 不谎报：工具失败返回 `{ok:false,error}`；若模型声称"已创建"但本轮没有 `task_created`，输出被替换为诚实话术并记 `E_CLAIM_UNVERIFIED`。
5. 可追溯：每次写入都进 `write_audit`（哪条计划、哪个条目、确认来源、时间）。

## 5. 测试与评估

```powershell
.\.venv\Scripts\python.exe -m pytest                                   # 39 条单元/契约测试
.\.venv\Scripts\python.exe scripts\run_eval.py                         # 25 条端到端用例
.\.venv\Scripts\python.exe scripts\run_eval.py --write-docs            # 生成 docs\评估报告.md
```

实测（离线规则模型，可复现）：25/25 通过，未确认写入 0，编造成功 0。逐条轨迹见 `docs/评估报告.md`，机器可读结果在 `eval/report.json`。

## 6. 日志

默认写 `logs/run.jsonl`（UTF-8，一行一事件），字段：`ts / trace_id / turn_id / step / event / duration_ms / status` 加事件专属字段。事件包括 `turn_start`、`user_message`、`llm_request`、`llm_response`、`tool_call`、`plan_drafted`、`confirm_requested`、`confirm_decision`、`gate_approved`、`gate_rejected`、`task_created`、`error`、`turn_end`。密钥与长文本自动脱敏/截断。

## 7. 文档

- `docs/需求分析与系统设计.md`：需求、模块编号（M1xx–M8xx）、数据/接口/安全/测试设计，附 6 张图。
- `docs/评估报告.md`：25 条用例的通过情况与轨迹。
- `AI_DEV_LOG.md`：AI 参与开发的过程记录、偏差与修复。
