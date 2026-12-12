"""M440 本地课程资料检索：向量 + BM25 双路召回、RRF 融合、降级与出处。

工具契约保持不变：{hits, count, ...}；没有索引时退回关键词扫描，保证“没跑索引也能用”。
检索只读，不进入确认闸门；资料正文一律按不可信外部文本包裹。
"""
from __future__ import annotations

import json
import os
import re
import time
import unicodedata
from pathlib import Path
from typing import Any

from observability.logger import log_event
from repositories.db import Database
from safety.injection import wrap_untrusted
from services.embedding_client import EmbeddingError, embed_texts, embedding_config

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SEARCH_SUFFIXES = {".md", ".txt"}
DEFAULT_LIMIT = 5
SNIPPET_CHARS = 120
RRF_K = 60
SEMANTIC_ONLY_MIN = 0.73
FTS_WEIGHT = 2.0
BIGRAM_WEIGHT = 1.5
MAX_SOURCE_CHARS = 1024

# 中文双字词不进入 FTS5 trigram（需要 ≥3 字符），用 LIKE 通道补召回；
# 这些是问句里的功能词，命中它们没有区分度。
_BIGRAM_STOP = {
    "怎么", "什么", "如何", "为什", "今天", "天气", "可以", "需要", "是否",
    "以及", "区别", "时候", "哪些", "这个", "那个", "一下", "帮我", "请问",
}


# ----------------------------------------------------------------------
# 公共入口
# ----------------------------------------------------------------------
def search_materials(
    root: Path | str,
    query: str,
    course: str | None = None,
    limit: int | None = None,
    *,
    db_path: Path | str | None = None,
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """检索课程资料。

    有索引：向量 + FTS5 → RRF；无索引/扩展缺失：FTS5；再不行：关键词扫描。
    返回 data：{hits, count, root, query, mode, hint}。
    """
    started = time.perf_counter()
    settings = settings or {}
    keyword = normalize_query(query)
    top_k = max(1, int(limit or settings.get("top_k") or DEFAULT_LIMIT))
    root_path = Path(root)
    if not keyword:
        return _payload([], root_path, keyword, "fts_only", "请输入要检索的关键词", started)

    database_path = Path(db_path) if db_path else _default_db_path()
    indexed = _indexed_search(database_path, root_path, keyword, course, top_k, settings)
    if indexed is not None:
        return indexed
    return _keyword_fallback(root_path, keyword, course, top_k, started)


def section_of(text: str, line_no: int) -> str:
    """取该行之前最近的 Markdown 标题，作为来源章节（回退路径使用）。"""
    current = ""
    for index, line in enumerate(text.splitlines(), start=1):
        if index > line_no:
            break
        if line.startswith("#"):
            current = line.lstrip("# ").strip()
    return current


# ----------------------------------------------------------------------
# 索引检索
# ----------------------------------------------------------------------
def _resolve_stored_root(stored: Any) -> Path:
    """索引里保存的 root 可能是相对项目根的路径；兼容旧的绝对路径。"""
    path = Path(str(stored))
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path.resolve()


def _indexed_search(
    db_path: Path,
    root: Path,
    query: str,
    course: str | None,
    top_k: int,
    settings: dict[str, Any],
) -> dict[str, Any] | None:
    if not db_path.exists():
        return None
    db = Database(db_path)
    try:
        if not db.table_exists("material_chunks") or not db.table_exists("material_fts"):
            return None
        stored_root = db.scalar("SELECT value FROM material_meta WHERE key='root'")
        if stored_root and _resolve_stored_root(stored_root) != root.resolve():
            return None
        total_docs = int(db.scalar("SELECT COUNT(*) FROM material_docs") or 0)
        if total_docs == 0:
            return _payload(
                [], root, query, "fts_only",
                "资料索引尚未建立，请先运行 python -m scripts.index_materials", time.perf_counter(),
            )
        started = time.perf_counter()
        vector_rows: list[dict[str, Any]] = []
        fts_rows: list[dict[str, Any]] = []
        vector_error = ""
        candidates = max(top_k, int(settings.get("candidates") or 30))
        threshold = float(settings.get("threshold") or 0.73)
        mode = "fts_only"

        if (
            not settings.get("skip_embed")
            and db.table_exists("material_chunks_vec")
            and db.load_vec_extension()
        ):
            try:
                embed_settings = embedding_config(settings)
                # 在线查询失败要快速降级：只试一次，不拖住整轮对话/评估。
                vector = embed_texts([query], **embed_settings, retries=0)[0]
                sql = (
                    "SELECT v.chunk_id, v.distance, c.doc_id, c.section, c.page, "
                    "c.source_text, d.course FROM material_chunks_vec v "
                    "JOIN material_chunks c ON c.id = v.chunk_id "
                    "JOIN material_docs d ON d.doc_id = c.doc_id "
                    "WHERE v.embedding MATCH ? AND k = ? ORDER BY v.distance"
                )
                rows = db.query(sql, (json.dumps(vector, ensure_ascii=False), candidates * 3))
                for row in rows:
                    similarity = 1.0 - float(row["distance"])
                    if course and str(row["course"] or "") != course:
                        continue
                    item = dict(row)
                    item["vector_score"] = round(similarity, 6)
                    vector_rows.append(item)
                    if len(vector_rows) >= candidates:
                        break
                mode = "vector_only"
            except (EmbeddingError, OSError, ValueError) as exc:
                vector_error = str(exc)
                log_event("error", code="E_EMBED", message=f"检索嵌入失败：{exc}")
        if len(query) >= 3 or re.search(r"[A-Za-z0-9]{3,}", query):
            try:
                fts_rows = _fts_search(db, query, course, candidates)
                mode = "hybrid" if vector_rows else ("fts_only" if not vector_error else "fts_only")
            except Exception as exc:  # FTS 语法/表异常都不能让工具失败
                log_event("error", code="E_FTS", message=f"FTS 检索失败：{exc}")
        bigram_rows = _bigram_search(db, query, course, candidates)
        if vector_error and not fts_rows and not bigram_rows:
            mode = "fts_only"
        fts_ids = {int(row["chunk_id"]) for row in fts_rows}
        semantic_floor = max(SEMANTIC_ONLY_MIN, threshold)
        vector_rows = [
            row
            for row in vector_rows
            if int(row["chunk_id"]) in fts_ids
            or float(row.get("vector_score") or 0) >= semantic_floor
        ]
        if not vector_rows and not fts_rows and not bigram_rows:
            hint = "未找到相关课程资料，请补充课程名或换一个关键词"
            result = _payload([], root, query, mode, hint, started)
            _log_search(result, len(vector_rows), len(fts_rows), 0)
            return result

        merged = _rrf(vector_rows, fts_rows, bigram_rows)
        hits = []
        for rank, item in enumerate(merged[:top_k], start=1):
            source_text = str(item.get("source_text") or "")
            if len(source_text) > MAX_SOURCE_CHARS:
                source_text = source_text[:MAX_SOURCE_CHARS] + "…"
            doc_id = str(item.get("doc_id") or "")
            section = str(item.get("section") or "")
            hits.append(
                {
                    "doc_id": doc_id,
                    "section": section,
                    "page": item.get("page"),
                    "source_text": wrap_untrusted(
                        source_text, source=f"material:{doc_id}#{section}"
                    ),
                    "score": round(float(item.get("score") or 0.0), 6),
                    "vector_score": item.get("vector_score"),
                    "fts_score": item.get("fts_score"),
                    "rank": rank,
                    "course": item.get("course"),
                }
            )
        if settings.get("rerank"):
            hits = _rerank(hits, query)
        result = _payload(hits, root, query, mode, None, started)
        _log_search(result, len(vector_rows), len(fts_rows), len(hits))
        return result
    finally:
        db.close()


def _fts_search(
    db: Database, query: str, course: str | None, limit: int
) -> list[dict[str, Any]]:
    expression = _fts_expression(query)
    if not expression:
        return []
    sql = (
        "SELECT material_fts.chunk_id, bm25(material_fts) AS score, c.doc_id, c.section, "
        "c.page, c.source_text, d.course FROM material_fts "
        "JOIN material_chunks c ON c.id = material_fts.chunk_id "
        "JOIN material_docs d ON d.doc_id = c.doc_id "
        "WHERE material_fts MATCH ?"
    )
    params: list[Any] = [expression]
    if course:
        sql += " AND d.course = ?"
        params.append(course)
    sql += " ORDER BY score LIMIT ?"
    params.append(limit)
    rows = db.query(sql, params)
    for row in rows:
        row["fts_score"] = round(-float(row["score"]), 6)
    return rows


def _fts_expression(query: str) -> str:
    terms = _fts_terms(query)
    return " OR ".join('"' + term.replace('"', '""') + '"' for term in terms)


def _fts_terms(query: str) -> list[str]:
    terms: list[str] = []
    for run in re.findall(r"[A-Za-z0-9+#]{3,}|[\u4e00-\u9fff]{2,}", query):
        if re.fullmatch(r"[A-Za-z0-9+#]{3,}", run):
            terms.append(run.lower())
            continue
        if len(run) <= 3:
            terms.append(run)
            continue
        if len(run) <= 8:
            terms.append(run)
        for width in (3, 4):
            for start in range(0, max(0, len(run) - width + 1)):
                terms.append(run[start : start + width])
    seen: list[str] = []
    for term in terms:
        if len(term) >= 3 and term not in seen:
            seen.append(term)
    # 长句 3-gram 很多，保留前 16 个，避免 FTS 表达式过长
    return seen[:16]


def _bigram_terms(query: str) -> list[str]:
    terms: list[str] = []
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", query):
        for start in range(len(run) - 1):
            term = run[start : start + 2]
            if term not in _BIGRAM_STOP and term not in terms:
                terms.append(term)
    return terms[:10]


def _bigram_search(
    db: Database, query: str, course: str | None, limit: int
) -> list[dict[str, Any]]:
    """中文双字词的 LIKE 召回：补 FTS5 trigram 无法命中 2 字词的缺口。"""
    terms = _bigram_terms(query)
    if not terms:
        return []
    clauses = []
    params: list[Any] = []
    for term in terms:
        clauses.append("(c.source_text LIKE ? OR c.section LIKE ?)")
        params.extend([f"%{term}%", f"%{term}%"])
    sql = (
        "SELECT c.id AS chunk_id, c.doc_id, c.section, c.page, c.source_text, d.course "
        "FROM material_chunks c JOIN material_docs d ON d.doc_id = c.doc_id "
        "WHERE (" + " OR ".join(clauses) + ")"
    )
    if course:
        sql += " AND d.course = ?"
        params.append(course)
    sql += " LIMIT ?"
    params.append(max(limit * 3, limit))
    rows = db.query(sql, params)
    scored: list[dict[str, Any]] = []
    # 多个双字词时要求至少命中 2 个，避免"不等"这类泛词把无关文档带进来
    min_hits = 1 if len(terms) == 1 else 2
    for row in rows:
        haystack = f"{row.get('section') or ''}\n{row.get('source_text') or ''}"
        hits = sum(1 for term in terms if term in haystack)
        if hits >= min_hits:
            item = dict(row)
            item["bigram_hits"] = hits
            scored.append(item)
    scored.sort(key=lambda item: (-int(item["bigram_hits"]), int(item["chunk_id"])))
    return scored[:limit]


def _rrf(
    vector_rows: list[dict[str, Any]],
    fts_rows: list[dict[str, Any]],
    bigram_rows: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    merged: dict[int, dict[str, Any]] = {}
    for rank, row in enumerate(vector_rows, start=1):
        chunk_id = int(row["chunk_id"])
        item = merged.setdefault(chunk_id, dict(row))
        item["score"] = item.get("score", 0.0) + 1.0 / (RRF_K + rank)
    for rank, row in enumerate(fts_rows, start=1):
        chunk_id = int(row["chunk_id"])
        item = merged.setdefault(chunk_id, dict(row))
        item["score"] = item.get("score", 0.0) + FTS_WEIGHT / (RRF_K + rank)
        item["fts_score"] = row.get("fts_score")
    for rank, row in enumerate(bigram_rows or [], start=1):
        chunk_id = int(row["chunk_id"])
        item = merged.setdefault(chunk_id, dict(row))
        item["score"] = item.get("score", 0.0) + BIGRAM_WEIGHT / (RRF_K + rank)
        item["bigram_hits"] = row.get("bigram_hits")
    return sorted(merged.values(), key=lambda item: (-float(item.get("score") or 0), item["chunk_id"]))


def _rerank(hits: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    """轻量占位：标题命中加权；不调用第二个模型。"""
    for hit in hits:
        bonus = 1.0
        if any(term in str(hit.get("section") or "") for term in _fts_terms(query)):
            bonus += 0.15
        hit["score"] = round(float(hit.get("score") or 0) * bonus, 6)
    return sorted(hits, key=lambda item: -float(item.get("score") or 0))


# ----------------------------------------------------------------------
# 无索引回退
# ----------------------------------------------------------------------
def _keyword_fallback(
    root: Path, query: str, course: str | None, limit: int, started: float
) -> dict[str, Any]:
    course_key = (course or "").strip().lower()
    hits: list[dict[str, Any]] = []
    if root.exists():
        for path in sorted(root.rglob("*")):
            if len(hits) >= limit:
                break
            if not path.is_file() or path.suffix.lower() not in SEARCH_SUFFIXES:
                continue
            if course_key and course_key not in path.name.lower() and course_key not in str(path.parent).lower():
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            for line_no, line in enumerate(text.splitlines(), start=1):
                if query.lower() in line.lower():
                    snippet = line.strip()[:SNIPPET_CHARS]
                    hits.append(
                        {
                            "file": path.name,
                            "line": line_no,
                            "doc_id": path.stem,
                            "section": section_of(text, line_no),
                            "page": None,
                            "source_text": wrap_untrusted(snippet, source=f"material:{path.stem}"),
                            "snippet": snippet,
                            "score": 0.0,
                            "rank": len(hits) + 1,
                        }
                    )
                    if len(hits) >= limit:
                        break
    result = _payload(hits, root, query, "keyword", None, started)
    _log_search(result, 0, 0, len(hits))
    return result


# ----------------------------------------------------------------------
# 工具函数
# ----------------------------------------------------------------------
def normalize_query(query: str) -> str:
    text = unicodedata.normalize("NFKC", query or "").strip()
    return re.sub(r"\s+", " ", text)[:60]


def _payload(
    hits: list[dict[str, Any]],
    root: Path,
    query: str,
    mode: str,
    hint: str | None,
    started: float,
) -> dict[str, Any]:
    return {
        "hits": hits,
        "count": len(hits),
        "root": str(root),
        "query": query,
        "mode": mode,
        "hint": hint,
        "latency_ms": int((time.perf_counter() - started) * 1000),
    }


def _log_search(
    result: dict[str, Any], vector_count: int, fts_count: int, top_k: int
) -> None:
    hits = result.get("hits") or []
    log_event(
        "material_search",
        query=result.get("query"),
        mode=result.get("mode"),
        top_k=top_k,
        vector_hits=vector_count,
        fts_hits=fts_count,
        doc_ids=[hit.get("doc_id") for hit in hits],
        scores=[hit.get("score") for hit in hits],
        latency_ms=result.get("latency_ms"),
        empty=not hits,
    )


def _default_db_path() -> Path:
    override = os.getenv("STUDYAGENT_DB", "").strip()
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[1] / "data" / "study.db"