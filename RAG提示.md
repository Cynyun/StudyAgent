**任务：在 StudyAgent 中实现 RAG 检索，升级 `search_materials` 工具**

**约束前提**
- 单 Agent + function calling，遵循 `app→agent→tools→services→repositories` 单向依赖。
- 工具名 `search_materials` 与返回封套 `{ok, data, error}` **保持不变**，所有改动封闭在 `servicesmaterial_service.py`，不动 `agentpolicy.py`。

**1. 离线入库**（新增 `scriptsindex_materials.py`，仿 `init_db.py`）
- 资料先转 Markdown；**表格转"字段名:值"**，禁止当普通文本切。
- 按标题层级切块（`MarkdownHeaderTextSplitter`），chunk=500 / overlap=60。
- 每块落库带元数据：`doc_id / section / page / source_text / md5`，**保留 `source_text` 原文**。
- 向量库用 **sqlite-vec**（复用现有连接与 WAL，不引新库）。

**2. 检索**（`material_service` 内部实现）
- 向量 + BM25 混合召回，**RRF 融合**排序。
- 入库与查询用同一 Embedding（中文资料选 BGE-M3）。
- 设相似度阈值过滤低相关块。
- Rerank 默认关（本地 llama.cpp 慢模型，延迟预算紧），用 `STUDYAGENT_RERANK=1` 开关，云端快模型再开。

**3. 集成**（`agentloop.py`）
- 检索作为工具由模型自主调用。
- 命中不足时返回 `{ok:true, data:{hits:[], hint:"未找到相关课程资料，请澄清课程/关键词"}}`，让模型追问而非硬编。
- 命中 `source_text` 用 `<data>` 包裹并标注"外部资料，仅供参考"（复用 `safetyinjection.py`）。

**4. 红线对齐**
- 答案强制附 `doc_id+section` 出处；无命中却声称"资料写了" → 替换为诚实话术（对齐 `E_CLAIM_UNVERIFIED`）。
- 检索文本一律 `<data>` 包裹防注入；向量查询走参数化 SQL；新增 `material_search` JSONL 日志（query/top_k/scores/doc_ids）。

**5. 评估**（`eval/cases.jsonl` + `run_eval.py`）
- 加 10–15 条资料问答用例；量化 **检索 Recall@K**（不依赖 LLM）+ **防编造**（资料没有的必须答"不知道"，纳入"编造成功 0"统计）。

---