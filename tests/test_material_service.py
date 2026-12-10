"""M440 资料检索的单元测试。"""
from __future__ import annotations

from pathlib import Path

from services.material_service import search_materials, section_of


def test_search_finds_keyword_with_section(tmp_path: Path) -> None:
    (tmp_path / "高数笔记.md").write_text(
        "# 第三章 导数\n导数定义\n洛必达法则\n", encoding="utf-8"
    )
    (tmp_path / "英语单词.txt").write_text("derivative 导数\n", encoding="utf-8")

    result = search_materials(tmp_path, "导数")

    assert result["count"] == 3
    files = {hit["file"] for hit in result["hits"]}
    assert files == {"高数笔记.md", "英语单词.txt"}
    assert all(hit["snippet"] for hit in result["hits"])


def test_search_respects_course_and_limit(tmp_path: Path) -> None:
    for index in range(5):
        (tmp_path / f"高数-{index}.md").write_text("导数\n", encoding="utf-8")
    (tmp_path / "英语.md").write_text("导数\n", encoding="utf-8")

    result = search_materials(tmp_path, "导数", course="高数", limit=2)

    assert result["count"] == 2
    assert all(hit["file"].startswith("高数") for hit in result["hits"])


def test_section_of_returns_nearest_heading() -> None:
    text = "# 第一章\n正文\n## 1.2 小节\n内容\n"
    assert section_of(text, 4) == "1.2 小节"
    assert section_of(text, 1) == "第一章"
