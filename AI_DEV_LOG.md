# AI_DEV_LOG

记录 AI（DeepSeek Harness / deepseek-flash）在实验三中的参与过程、关键决策与偏差修复。原则：AI 产出必须可复核——每一处"AI 改了设计"都写清原因与验证方式。

## 1. 参与方式

| 阶段 | AI 做的事 | 人工介入 |
| --- | --- | --- |
| 需求分析 | 读取 `D:\SE\实验三.docx`，抽取 P3-F01..F10、3 个必做工具、20 条验收口径、评分项 | 提供 docx、确认范围 |
| 设计 | 生成 `docs/需求分析与系统设计.md`（11 节 + 3 附录）与 6 张 drawio 图（用例/架构/时序/模块/ER/状态机） | 逐图微调布局与文案 |
| 实现 | 按设计文档生成 25 个核心 `.py` + `schema.sql`/`seed.sql` | 确认"先设计后编码"的边界，未改业务口径 |
| 测试 | 39 条 pytest、25 条端到端用例、离线规则模型、评估报告生成；真实模型四轮复测 | 提供本地模型服务 |
| 收尾 | README、本日志、设计文档增量登记 | —— |

## 2. 时间线（2026-12-03 ~ 12-04）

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

## 3. 关键决策与理由

| 决策 | 理由 |
| --- | --- |
| 确认判定表放 `safety/confirmation.py`（而非设计初稿的 M620） | 判定结果直接触发 `ApprovalHandle` 签发；跨包会让 M610 反向依赖 M620，破坏 ADP |
| `draft_study_plan` 新增 `exclude_weekdays` | "周六没空"是真实约束，交给模型换算日期易错；参数化后可确定性测试（TC-B3） |
| 手动写入也写审计（`manual-<uuid>`） | 否则手动创建成为审计盲区，"每条 task 可追溯"不成立；此缺陷由评估用例发现 |
| 离线模式内置规则模型 `eval/fake_llm.py` | 评测必须可复现且不烧 Token；真实模型只影响"措辞"，安全边界在结构层 |
| 幂等检查前置于凭证校验 | 部分成功（PARTIAL/CONSUMED）后模型重试同一条目应返回首次结果，而不是报错 |
| 工具层永不抛异常，统一封套 | 模型看到的是结构化错误，能自行改参数；异常上抛会中断整轮 |

## 4. AI 产出的人工复核点

- 6 张图逐张目检并手工微调（生命线间距、ER 关系线、状态机节点位置）。
- 评估用例的期望值（工具集、创建条数范围、关键词）逐条确认，避免"用实现倒推用例"。
- `README` 中的命令全部实跑过：`pytest` 39 passed、`run_eval.py` 25/25、`--demo --offline` 退出码 0。

## 5. 环境与已知限制

- 运行环境：Windows + Python 3.12.11（`.venv`），依赖 `openai>=1.40`、`python-dotenv`、`pytest`。
- 在线模型链路已用本地 llama.cpp + 27B 量化模型实测（非 OpenAI 托管服务）：四轮多步任务跑通，单轮 20–30 s、确认轮约 50 s。严格模板导致的"system 必须在最前"缺陷已修复并回归，详见 `docs/真实模型测试记录.md`。
- 离线规则模型仍是 25 条评估的基准：它覆盖工具选择与多步编排，真实模型只影响措辞，安全判定由结构层（闸门/参数校验/审计）兜底。
- Windows 控制台默认 GBK，直接运行时中文可能显示为乱码；加 `PYTHONIOENCODING=utf-8` 或 `chcp 65001` 即可，日志文件本身是 UTF-8。
- `safety/confirmation.py` 的 `reject()` 里原有一行对 `PlanDraft` 写入不存在的 `note` 字段（无害但多余），收尾时已删除并回归测试。

## 6. 可复现命令

```powershell
.\.venv\Scripts\python.exe scripts\init_db.py --force
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe scripts\run_eval.py --write-docs
.\.venv\Scripts\python.exe app\main.py --demo --offline
```
