"""M870/M440 的 RAG 入库与检索测试：不依赖嵌入服务，走 FTS5 通道。"""
from __future__ import annotations

from pathlib import Path

from app.config import load_config
from scripts.index_materials import chunk_markdown, index_materials
from services.material_service import search_materials
from safety.injection import strip_untrusted


def test_chunk_markdown_keeps_heading_path_and_table_atomic() -> None:
    text = "# 第三章 传输层\n## 3.2 三次握手\n\n| 字段 | 值 |\n| --- | --- |\n| SYN | 1 |\n"
    chunks = chunk_markdown(text, "计算机网络")
    assert chunks
    assert chunks[0]["section"] == "第三章 传输层 > 3.2 三次握手"
    assert "| SYN | 1 |" in chunks[0]["text"]


def _root(tmp_path: Path) -> Path:
    root = tmp_path / "materials"
    (root / "计算机网络").mkdir(parents=True)
    (root / "计算机网络" / "net101-tcp.md").write_text(
        "---\ncourse: 计算机网络\ncode: net101\ntitle: TCP 笔记\n---\n"
        "# 第三章 传输层\n## 3.2 三次握手\n"
        "客户端发送 SYN=1，服务端回复 SYN+ACK，客户端再发 ACK。\n"
        "## 3.3 四次挥手\n"
        "主动关闭方发送 FIN，另一方先 ACK，等数据发完再发 FIN。\n",
        encoding="utf-8",
    )
    return root


def test_index_then_fts_search_returns_section_and_wrapped_source(tmp_path: Path) -> None:
    config = load_config(offline=True)
    root = _root(tmp_path)
    db_path = tmp_path / "study.db"
    stats = index_materials(
        root, db_path, config.rag_schema_path, rebuild=True, no_embed=True
    )
    assert stats["docs"] == 1
    assert stats["chunks"] >= 2
    assert stats["vec"] is False

    result = search_materials(root, "三次握手", db_path=db_path)
    assert result["mode"] == "fts_only"
    assert result["count"] >= 1
    top = result["hits"][0]
    assert top["doc_id"] == "net101-tcp"
    assert "3.2 三次握手" in top["section"]
    assert top["source_text"].startswith("<data source=")
    assert "传输层 &gt; 3.2" in top["source_text"]
    assert strip_untrusted(top["source_text"]).startswith("客户端发送 SYN=1")


def test_irrelevant_query_returns_empty_hint(tmp_path: Path) -> None:
    config = load_config(offline=True)
    root = _root(tmp_path)
    db_path = tmp_path / "study.db"
    index_materials(root, db_path, config.rag_schema_path, rebuild=True, no_embed=True)

    result = search_materials(root, "红烧肉怎么做", db_path=db_path)

    assert result["count"] == 0
    assert result["hits"] == []
    assert "未找到" in result["hint"]


def test_second_index_skips_unchanged_doc(tmp_path: Path) -> None:
    config = load_config(offline=True)
    root = _root(tmp_path)
    db_path = tmp_path / "study.db"
    index_materials(root, db_path, config.rag_schema_path, no_embed=True)
    stats = index_materials(root, db_path, config.rag_schema_path, no_embed=True)

    assert stats["docs"] == 0
    assert stats["skipped"] == 1


def test_index_does_not_leak_across_roots(tmp_path: Path) -> None:
    config = load_config(offline=True)
    root = _root(tmp_path)
    other = tmp_path / "other"
    other.mkdir()
    (other / "notes.md").write_text("# 高数\n导数定义\n", encoding="utf-8")
    db_path = tmp_path / "study.db"
    index_materials(root, db_path, config.rag_schema_path, no_embed=True)

    result = search_materials(other, "三次握手", db_path=db_path)

    assert result["mode"] == "keyword"