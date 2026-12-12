"""M870 离线资料索引：Markdown/文本/Word → 切块 → 嵌入 → SQLite（FTS5 + vec0）。

用法：
    python -m scripts.index_materials                 # 增量
    python -m scripts.index_materials --rebuild       # 全量重建
    python -m scripts.index_materials --doc cs101-avl-tree
    python -m scripts.index_materials --dry-run       # 只切块，不写库
    python -m scripts.index_materials --no-embed      # 只建 FTS5（嵌入服务不可用时）

设计：docs/RAG方案.md 第 5–6 节。索引只写 material_* 表，不触碰业务三表。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
import unicodedata
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import load_config  # noqa: E402
from observability.logger import log_event  # noqa: E402
from repositories.db import Database  # noqa: E402
from services.embedding_client import EmbeddingError, embed_texts, embedding_config  # noqa: E402

CHUNK_SIZE = 500
CHUNK_OVERLAP = 60
MIN_CHUNK = 24
MAX_ATOMIC = 1200
SUFFIXES = {".md", ".txt", ".docx"}
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


# ----------------------------------------------------------------------
# 文档转换
# ----------------------------------------------------------------------
def read_markdown(path: Path) -> tuple[str, dict[str, str]]:
    """读取 .md/.txt；返回 (正文, frontmatter)。"""
    text = path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    meta: dict[str, str] = {}
    if text.startswith("---\n"):
        end = text.find("\n---", 4)
        if end != -1:
            head = text[4:end]
            for line in head.splitlines():
                if ":" in line:
                    key, value = line.split(":", 1)
                    meta[key.strip().lower()] = value.strip().strip('"').strip("'")
            text = text[end + 4 :].lstrip("\n")
    return text, meta


def docx_to_markdown(path: Path) -> tuple[str, dict[str, str]]:
    """用标准库解析 docx：标题映射 #，表格转“字段: 值”，不引入 python-docx。"""
    try:
        with zipfile.ZipFile(path) as archive:
            xml = archive.read("word/document.xml")
    except (KeyError, OSError, zipfile.BadZipFile) as exc:
        raise ValueError(f"无法读取 docx：{exc}") from exc
    root = ET.fromstring(xml)
    body = root.find(f"{_W}body")
    if body is None:
        return "", {}

    lines: list[str] = []
    page = 1
    for child in list(body):
        if child.tag == f"{_W}p":
            text = "".join(node.text or "" for node in child.iter(f"{_W}t")).strip()
            if any(
                br.get(f"{_W}type") == "page" for br in child.iter(f"{_W}br")
            ):
                page += 1
                lines.append(f"<!-- page: {page} -->")
            if not text:
                continue
            style = child.find(f".//{_W}pStyle")
            value = style.get(f"{_W}val", "") if style is not None else ""
            match = re.search(r"(?:Heading|标题)\s*([1-6])", value, re.I)
            if match:
                lines.append("#" * int(match.group(1)) + " " + text)
            else:
                lines.append(text)
        elif child.tag == f"{_W}tbl":
            rows: list[str] = []
            for tr in child.findall(f"{_W}tr"):
                cells = [
                    "".join(node.text or "" for node in tc.iter(f"{_W}t")).strip()
                    for tc in tr.findall(f"{_W}tc")
                ]
                cells = [cell for cell in cells if cell]
                if not cells:
                    continue
                if len(cells) == 1:
                    rows.append(f"- {cells[0]}")
                else:
                    rows.append(f"- {cells[0]}: {' | '.join(cells[1:])}")
            if rows:
                lines.extend(["", "\n".join(rows), ""])
    return "\n".join(lines), {}


def load_document(path: Path) -> tuple[str, dict[str, str], int | None]:
    if path.suffix.lower() == ".docx":
        text, meta = docx_to_markdown(path)
    else:
        text, meta = read_markdown(path)
    page_numbers = [int(m.group(1)) for m in re.finditer(r"<!-- page: (\d+) -->", text)]
    pages = max(page_numbers, default=0)
    return text, meta, pages or None


def slugify(value: str, limit: int = 58) -> str:
    text = unicodedata.normalize("NFKC", value or "").strip().lower()
    text = re.sub(r"[^0-9a-z\u4e00-\u9fff+#]+", "-", text)
    text = re.sub(r"-+", "-", text).strip("-")
    return (text or "doc")[:limit]


def doc_identity(path: Path, meta: dict[str, str], root: Path) -> tuple[str, str, str]:
    course = meta.get("course") or path.parent.name
    code = meta.get("code") or ""
    stem = path.stem
    prefix = slugify(code) if code else slugify(course)
    body = slugify(stem)
    if code and body.startswith(slugify(code) + "-"):
        doc_id = body
    else:
        doc_id = f"{prefix}-{body}"
    title = meta.get("title") or stem
    return doc_id, course, title


# ----------------------------------------------------------------------
# 切块
# ----------------------------------------------------------------------
def _section(stack: list[tuple[int, str]], fallback: str) -> str:
    return " > ".join(title for _, title in stack) if stack else fallback


def chunk_markdown(text: str, fallback_title: str) -> list[dict[str, Any]]:
    """按标题层级与 500/60 窗口切块；表格/代码块尽量保持原子。"""
    blocks: list[dict[str, Any]] = []
    stack: list[tuple[int, str]] = []
    buffer: list[str] = []
    page: int | None = None
    buffer_page: int | None = None
    in_fence = False
    fence_lines: list[str] = []

    def flush() -> None:
        nonlocal buffer, buffer_page
        body = "\n".join(buffer).strip()
        if body:
            blocks.append(
                {
                    "section": _section(stack, fallback_title),
                    "page": buffer_page,
                    "text": body,
                    "atomic": False,
                }
            )
        buffer = []
        buffer_page = None

    lines = text.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index]
        page_match = re.match(r"<!-- page: (\d+) -->", line.strip())
        if page_match:
            flush()
            page = int(page_match.group(1))
            index += 1
            continue
        if line.strip().startswith("```"):
            if in_fence:
                fence_lines.append(line)
                blocks.append(
                    {
                        "section": _section(stack, fallback_title),
                        "page": page,
                        "text": "\n".join(fence_lines).strip(),
                        "atomic": True,
                    }
                )
                in_fence = False
                fence_lines = []
            else:
                flush()
                in_fence = True
                fence_lines = [line]
            index += 1
            continue
        if in_fence:
            fence_lines.append(line)
            index += 1
            continue
        heading = re.match(r"^(#{1,6})\s+(.+?)\s*$", line)
        if heading:
            flush()
            level = len(heading.group(1))
            stack = [(old_level, title) for old_level, title in stack if old_level < level]
            stack.append((level, heading.group(2).strip()))
            index += 1
            continue
        if not line.strip():
            flush()
            index += 1
            continue
        if line.lstrip().startswith("|"):
            flush()
            table: list[str] = []
            while index < len(lines) and lines[index].lstrip().startswith("|"):
                table.append(lines[index].strip())
                index += 1
            blocks.append(
                {
                    "section": _section(stack, fallback_title),
                    "page": page,
                    "text": "\n".join(table),
                    "atomic": True,
                }
            )
            continue
        if not buffer:
            buffer_page = page
        buffer.append(line)
        index += 1
    flush()

    chunks: list[dict[str, Any]] = []
    current: list[str] = []
    current_section = ""
    current_page: int | None = None

    def emit(body: str, section: str, page_no: int | None) -> None:
        body = body.strip()
        if len(body) < MIN_CHUNK:
            return
        chunks.append(
            {"section": section, "page": page_no, "text": body, "token_len": len(body)}
        )

    def flush_chunk() -> None:
        nonlocal current, current_section, current_page
        if current:
            emit("\n".join(current), current_section, current_page)
        current = []
        current_page = None

    for block in blocks:
        body = block["text"]
        section = block["section"]
        if len(body) < MIN_CHUNK:
            continue
        if block["atomic"] or len(body) > CHUNK_SIZE:
            flush_chunk()
            if len(body) <= MAX_ATOMIC:
                emit(body, section, block["page"])
                continue
            start = 0
            while start < len(body):
                piece = body[start : start + CHUNK_SIZE]
                emit(piece, section, block["page"])
                if start + CHUNK_SIZE >= len(body):
                    break
                start += CHUNK_SIZE - CHUNK_OVERLAP
            continue
        if current and (section != current_section or len("\n".join(current)) + len(body) + 1 > CHUNK_SIZE):
            tail = "\n".join(current)[-CHUNK_OVERLAP:]
            flush_chunk()
            current = [tail, body] if section == current_section else [body]
            current_section = section
            current_page = block["page"]
        else:
            if not current:
                current_section = section
                current_page = block["page"]
            current.append(body)
    flush_chunk()
    return chunks


# ----------------------------------------------------------------------
# 索引
# ----------------------------------------------------------------------
def _md5(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def _ensure_vec_table(db: Database, dim: int) -> None:
    if not db.load_vec_extension():
        raise RuntimeError("sqlite-vec 未安装或加载失败；可用 --no-embed 建 FTS5 索引")
    db.conn.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS material_chunks_vec USING vec0("
        f"chunk_id INTEGER PRIMARY KEY, embedding FLOAT[{int(dim)}] distance_metric=cosine)"
    )


def _set_meta(db: Database, key: str, value: str) -> None:
    db.execute(
        "INSERT INTO material_meta(key,value) VALUES (?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )


def _delete_doc(db: Database, doc_id: str, vec: bool) -> None:
    ids = [
        int(row["id"])
        for row in db.query("SELECT id FROM material_chunks WHERE doc_id=?", (doc_id,))
    ]
    with db.transaction() as conn:
        for chunk_id in ids:
            conn.execute("DELETE FROM material_fts WHERE chunk_id=?", (chunk_id,))
            if vec:
                conn.execute("DELETE FROM material_chunks_vec WHERE chunk_id=?", (chunk_id,))
        conn.execute("DELETE FROM material_chunks WHERE doc_id=?", (doc_id,))
        conn.execute("DELETE FROM material_docs WHERE doc_id=?", (doc_id,))


def index_materials(
    root: Path | str,
    db_path: Path | str,
    rag_schema_path: Path | str,
    *,
    rebuild: bool = False,
    prune: bool = False,
    only_doc: str | None = None,
    dry_run: bool = False,
    no_embed: bool = False,
    batch: int = 16,
    embed_settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """执行一次索引；返回统计。任何写入错误都会抛出，不留下半份文档。"""
    root_path = Path(root)
    db = Database(db_path)
    db.init_rag_schema(rag_schema_path)
    settings = dict(embed_settings or {})
    if not settings:
        # 命令行与测试直接调用时也走同一份配置，避免把服务地址/模型写死在这里
        settings = load_config().rag_settings()
    vec = False
    dim = int(settings["embed_dim"])
    if not no_embed:
        _ensure_vec_table(db, dim)
        vec = True
        model = str(settings.get("embed_model") or "")
        stored_model = db.scalar("SELECT value FROM material_meta WHERE key='embed_model'")
        stored_dim = db.scalar("SELECT value FROM material_meta WHERE key='embed_dim'")
        if (stored_model and stored_model != model) or (stored_dim and int(stored_dim) != dim):
            db.close()
            raise RuntimeError("嵌入模型/维度与现有索引不一致，请加 --rebuild 重建")

    if rebuild and not dry_run:
        # vec0 的 DROP 不能在显式事务里执行，先单独删除再重建
        if db.table_exists("material_chunks_vec"):
            if db.load_vec_extension():
                db.conn.execute("DROP TABLE material_chunks_vec")
            elif not no_embed:
                db.close()
                raise RuntimeError("sqlite-vec 未安装或加载失败，无法重建向量表")
        with db.transaction() as conn:
            conn.execute("DELETE FROM material_fts")
            conn.execute("DELETE FROM material_chunks")
            conn.execute("DELETE FROM material_docs")
            conn.execute("DELETE FROM material_meta")
        if vec:
            _ensure_vec_table(db, dim)

    paths = sorted(
        path
        for path in root_path.rglob("*")
        if path.is_file()
        and path.suffix.lower() in SUFFIXES
        and not any(part.startswith(".") for part in path.relative_to(root_path).parts)
        and path.name.lower() != "readme.md"
    ) if root_path.exists() else []
    if only_doc:
        filtered = []
        for path in paths:
            text, meta, _ = load_document(path)
            doc_id, _, _ = doc_identity(path, meta, root_path)
            if doc_id == only_doc or path.stem == only_doc:
                filtered.append(path)
        paths = filtered

    stats = {"docs": 0, "chunks": 0, "skipped": 0, "rebuilt": rebuild, "vec": vec}
    started = time.perf_counter()
    seen_paths: set[str] = set()
    for number, path in enumerate(paths, start=1):
        rel = path.relative_to(root_path).as_posix()
        seen_paths.add(rel)
        raw = path.read_bytes()
        digest = _md5(raw)
        text, meta, pages = load_document(path)
        doc_id, course, title = doc_identity(path, meta, root_path)
        existing = db.query_one("SELECT md5,path FROM material_docs WHERE doc_id=?", (doc_id,))
        if existing and existing["md5"] == digest and not rebuild:
            stats["skipped"] += 1
            print(f"[{number}/{len(paths)}] {rel} 跳过（md5 未变）")
            continue
        chunks = chunk_markdown(text, title)
        if dry_run:
            print(f"[{number}/{len(paths)}] {doc_id} {len(chunks)} chunks")
            for chunk in chunks:
                print(f"  - {chunk['section']} ({chunk['token_len']} 字)")
            stats["docs"] += 1
            stats["chunks"] += len(chunks)
            continue

        vectors: list[list[float]] = []
        embed_ms = 0
        if vec:
            started_embed = time.perf_counter()
            try:
                vectors = embed_texts(
                    [chunk["text"] for chunk in chunks],
                    **embedding_config(settings),
                    batch_size=batch,
                )
            except EmbeddingError as exc:
                db.close()
                raise RuntimeError(f"{path.name} 嵌入失败：{exc}") from exc
            embed_ms = int((time.perf_counter() - started_embed) * 1000)

        _delete_doc(db, doc_id, vec)
        with db.transaction() as conn:
            conn.execute(
                "INSERT INTO material_docs(doc_id,path,course,title,md5,mtime,pages,created_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (
                    doc_id, rel, course, title, digest,
                    datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat(timespec="seconds"),
                    pages, datetime.now().astimezone().isoformat(timespec="seconds"),
                ),
            )
            for chunk_index, chunk in enumerate(chunks):
                cursor = conn.execute(
                    "INSERT INTO material_chunks(doc_id,chunk_index,section,page,source_text,token_len,md5) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (
                        doc_id, chunk_index, chunk["section"], chunk["page"], chunk["text"],
                        chunk["token_len"], _md5(chunk["text"].encode("utf-8")),
                    ),
                )
                chunk_id = int(cursor.lastrowid or 0)
                conn.execute(
                    "INSERT INTO material_fts(chunk_id,section,source_text) VALUES (?,?,?)",
                    (chunk_id, chunk["section"], chunk["text"]),
                )
                if vec:
                    conn.execute(
                        "INSERT INTO material_chunks_vec(chunk_id,embedding) VALUES (?,?)",
                        (chunk_id, json.dumps(vectors[chunk_index], ensure_ascii=False)),
                    )
        stats["docs"] += 1
        stats["chunks"] += len(chunks)
        log_event(
            "material_index",
            doc_id=doc_id,
            chunks=len(chunks),
            embed_ms=embed_ms,
            skipped=False,
            rebuilt=rebuild,
        )
        print(f"[{number}/{len(paths)}] {rel} {len(chunks)} chunks")

    if prune and not dry_run:
        for row in db.query("SELECT doc_id,path FROM material_docs"):
            if row["path"] not in seen_paths and (only_doc is None):
                _delete_doc(db, row["doc_id"], vec)
                stats["skipped"] += 1

    if not dry_run:
        _set_meta(db, "schema_version", "1")
        # 相对项目根保存，项目整体搬家后索引仍然可用
        try:
            stored_root = root_path.resolve().relative_to(ROOT).as_posix()
        except ValueError:
            stored_root = str(root_path.resolve())
        _set_meta(db, "root", stored_root)
        _set_meta(db, "embed_dim", str(dim))
        _set_meta(db, "embed_model", str(settings.get("embed_model") or "none"))
        _set_meta(db, "indexed_at", datetime.now().astimezone().isoformat(timespec="seconds"))
        _set_meta(db, "mode", "hybrid" if vec else "fts_only")
    stats["elapsed_ms"] = int((time.perf_counter() - started) * 1000)
    db.close()
    return stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="建立 StudyAgent 课程资料索引")
    parser.add_argument("--root", default=None, help="资料目录，默认 materials/")
    parser.add_argument("--db", default=None, help="数据库路径，默认 data/study.db")
    parser.add_argument("--rebuild", action="store_true", help="清空后全量重建")
    parser.add_argument("--prune", action="store_true", help="清理已删除文件对应的索引")
    parser.add_argument("--doc", default=None, help="只重建指定 doc_id/文件名")
    parser.add_argument("--dry-run", action="store_true", help="只切块，不写库")
    parser.add_argument("--no-embed", action="store_true", help="只建 FTS5，不调用嵌入服务")
    parser.add_argument("--batch", type=int, default=16, help="嵌入批大小")
    args = parser.parse_args(argv)

    config = load_config()
    root = Path(args.root) if args.root else config.materials_dir
    db_path = Path(args.db) if args.db else config.db_path
    if not root.exists():
        print(f"资料目录不存在：{root}")
        return 2
    settings = config.rag_settings()
    try:
        stats = index_materials(
            root, db_path, config.rag_schema_path,
            rebuild=args.rebuild, prune=args.prune, only_doc=args.doc,
            dry_run=args.dry_run, no_embed=args.no_embed, batch=args.batch,
            embed_settings=settings,
        )
    except RuntimeError as exc:
        print(f"索引失败：{exc}")
        return 1
    print(
        f"完成：文档 {stats['docs']}，切块 {stats['chunks']}，跳过 {stats['skipped']}，"
        f"向量 {'开' if stats['vec'] else '关'}，耗时 {stats['elapsed_ms']} ms"
    )
    print(f"数据库：{db_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())