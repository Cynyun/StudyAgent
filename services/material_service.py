"""M440 本地课程资料检索：目录扫描、关键词匹配、章节定位（选做）。"""
from __future__ import annotations

from pathlib import Path
from typing import Any

SEARCH_SUFFIXES = {".md", ".txt"}
DEFAULT_LIMIT = 10
SNIPPET_CHARS = 120


def search_materials(
    root: Path | str,
    query: str,
    course: str | None = None,
    limit: int = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """在 root 下递归检索 query，返回 {hits, count, root}；只读，不建索引。"""
    root_path = Path(root)
    keyword = (query or "").strip().lower()
    course_key = (course or "").strip().lower()
    hits: list[dict[str, Any]] = []
    if keyword and root_path.exists():
        for path in sorted(root_path.rglob("*")):
            if len(hits) >= limit:
                break
            if not path.is_file() or path.suffix.lower() not in SEARCH_SUFFIXES:
                continue
            if course_key and course_key not in path.name.lower():
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            for line_no, line in enumerate(text.splitlines(), start=1):
                if keyword in line.lower():
                    hits.append(
                        {
                            "file": path.name,
                            "line": line_no,
                            "section": section_of(text, line_no),
                            "snippet": line.strip()[:SNIPPET_CHARS],
                        }
                    )
                    if len(hits) >= limit:
                        break
    return {"hits": hits, "count": len(hits), "root": str(root_path)}


def section_of(text: str, line_no: int) -> str:
    """取该行之前最近的 Markdown 标题，作为来源章节。"""
    current = ""
    for index, line in enumerate(text.splitlines(), start=1):
        if index > line_no:
            break
        if line.startswith("#"):
            current = line.lstrip("# ").strip()
    return current
