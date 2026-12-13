"""M451 附件服务：类型校验、全文提取、内容寻址缓存与会话关联。

存储约定（全部在项目内）：
  data/attachments/originals/<sha256><ext>
  data/attachments/extracted/<sha256>.txt
  data/attachments/images/<sha256><ext>
  data/attachments/.tmp/                 （同目录临时文件，原子替换）

SQLite 只存元数据与相对路径；同一 sha256 只提取一次。
"""
from __future__ import annotations

import base64
import hashlib
import io
import mimetypes
import os
import re
import uuid
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from agent.attachments import AttachmentInput
from repositories.db import Database

MAX_TEXT_ATTACHMENTS = 5
MAX_IMAGE_ATTACHMENTS = 10
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_TOTAL_BYTES = 30 * 1024 * 1024
LARGE_TEXT_CHARS = 1000

TEXT_EXTS = {
    ".txt", ".md", ".markdown", ".csv", ".json", ".log", ".yaml", ".yml",
    ".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".c", ".h", ".cpp", ".hpp",
    ".cs", ".go", ".rs", ".sql", ".sh", ".toml", ".ini", ".cfg", ".tex",
}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
PDF_EXTS = {".pdf"}
DOCX_EXTS = {".docx"}
ALLOWED_EXTS = TEXT_EXTS | IMAGE_EXTS | PDF_EXTS | DOCX_EXTS

MIME_BY_EXT = {
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".csv": "text/csv",
    ".json": "application/json",
    ".log": "text/plain",
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}


class AttachmentError(Exception):
    def __init__(self, code: str, message: str, *, field: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.field = field


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _safe_name(name: str) -> str:
    raw = Path(str(name or "")).name.replace("\\", "/").split("/")[-1]
    raw = re.sub(r"[\x00-\x1f\x7f]", "", raw).strip().strip(".")
    raw = re.sub(r'[<>:"/\\|?*]', "_", raw)
    if not raw:
        raw = "attachment"
    if len(raw) > 120:
        stem = Path(raw).stem[:80]
        raw = stem + Path(raw).suffix
    return raw


def _kind_for(ext: str) -> str:
    if ext in IMAGE_EXTS:
        return "image"
    if ext in PDF_EXTS:
        return "pdf"
    if ext in DOCX_EXTS:
        return "docx"
    return "text"


def _detect_kind(filename: str, data: bytes) -> tuple[str, str, str]:
    """返回 (kind, mime, ext)；扩展名与文件头双重校验。"""
    safe = _safe_name(filename)
    ext = Path(safe).suffix.lower()
    if ext not in ALLOWED_EXTS:
        raise AttachmentError(
            "E_ATTACHMENT_TYPE",
            f"不支持的文件类型：{ext or '无扩展名'}。支持 txt/md/csv/json/pdf/docx/png/jpg/webp。",
            field="file",
        )
    if not data:
        raise AttachmentError("E_ATTACHMENT_EMPTY", "文件为空", field="file")
    kind = _kind_for(ext)
    if kind == "image":
        if ext == ".png" and not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise AttachmentError("E_ATTACHMENT_TYPE", "文件内容不是有效的 PNG 图片", field="file")
        if ext in {".jpg", ".jpeg"} and not data.startswith(b"\xff\xd8\xff"):
            raise AttachmentError("E_ATTACHMENT_TYPE", "文件内容不是有效的 JPEG 图片", field="file")
        if ext == ".webp" and not (data[:4] == b"RIFF" and data[8:12] == b"WEBP"):
            raise AttachmentError("E_ATTACHMENT_TYPE", "文件内容不是有效的 WebP 图片", field="file")
        if len(data) > MAX_IMAGE_BYTES:
            raise AttachmentError("E_ATTACHMENT_SIZE", "单张图片不能超过 5 MB", field="file")
    elif kind == "pdf":
        if not data.startswith(b"%PDF-"):
            raise AttachmentError("E_ATTACHMENT_TYPE", "文件内容不是有效的 PDF", field="file")
    elif kind == "docx":
        if not data.startswith(b"PK"):
            raise AttachmentError("E_ATTACHMENT_TYPE", "文件内容不是有效的 DOCX", field="file")
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                if "word/document.xml" not in zf.namelist():
                    raise ValueError("missing word/document.xml")
        except Exception as exc:
            raise AttachmentError("E_ATTACHMENT_TYPE", "文件内容不是有效的 DOCX", field="file") from exc
    else:
        if b"\x00" in data[:4096]:
            raise AttachmentError("E_ATTACHMENT_TYPE", "文本文件包含二进制内容", field="file")
    if len(data) > MAX_FILE_BYTES:
        raise AttachmentError("E_ATTACHMENT_SIZE", "单个文件不能超过 10 MB", field="file")
    mime = MIME_BY_EXT.get(ext) or mimetypes.guess_type(safe)[0] or "application/octet-stream"
    return kind, mime, ext


def _decode_text(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _extract(kind: str, data: bytes, filename: str) -> tuple[str, int, int]:
    """返回 (text, char_count, page_count)；图片返回空文本。"""
    if kind == "text":
        text = _decode_text(data).replace("\r\n", "\n")
        return text, len(text), 0
    if kind == "pdf":
        try:
            from pypdf import PdfReader
        except Exception as exc:
            raise AttachmentError("E_ATTACHMENT_DEPENDENCY", "缺少 pypdf，无法解析 PDF") from exc
        try:
            reader = PdfReader(io.BytesIO(data))
            pages = [(page.extract_text() or "") for page in reader.pages]
        except Exception as exc:
            raise AttachmentError("E_ATTACHMENT_PARSE", f"解析 PDF 失败：{exc}") from exc
        text = "\n\n".join(part.strip() for part in pages if part.strip())
        return text, len(text), len(pages)
    if kind == "docx":
        try:
            import docx
        except Exception as exc:
            raise AttachmentError("E_ATTACHMENT_DEPENDENCY", "缺少 python-docx，无法解析 DOCX") from exc
        try:
            document = docx.Document(io.BytesIO(data))
            parts: list[str] = []
            for paragraph in document.paragraphs:
                if paragraph.text.strip():
                    parts.append(paragraph.text.strip())
            for table in document.tables:
                for row in table.rows:
                    cells = [cell.text.strip() for cell in row.cells]
                    if not any(cells):
                        continue
                    if len(cells) == 2:
                        parts.append(f"{cells[0]}: {cells[1]}")
                    else:
                        parts.append(" | ".join(cells))
        except Exception as exc:
            raise AttachmentError("E_ATTACHMENT_PARSE", f"解析 DOCX 失败：{exc}") from exc
        text = "\n".join(parts)
        return text, len(text), 0
    return "", 0, 0


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{uuid.uuid4().hex}.tmp"
    tmp.write_bytes(data)
    os.replace(tmp, path)


def ensure_dirs(root: Path) -> None:
    for name in ("originals", "extracted", "images", ".tmp"):
        (Path(root) / name).mkdir(parents=True, exist_ok=True)


def store_upload(
    db: Database,
    root: str | Path,
    session_id: str,
    filename: str,
    data: bytes,
) -> dict[str, Any]:
    """保存并提取一个附件；同一 sha256 复用提取结果。"""
    root = Path(root).resolve()
    ensure_dirs(root)
    if len(data) > MAX_TOTAL_BYTES:
        raise AttachmentError("E_ATTACHMENT_SIZE", "单次附件不能超过 30 MB", field="file")
    kind, mime, ext = _detect_kind(filename, data)
    safe_name = _safe_name(filename)
    digest = hashlib.sha256(data).hexdigest()

    row = db.query_one("SELECT * FROM attachment_files WHERE sha256 = ?", (digest,))
    cached = row is not None
    if row is not None:
        extracted_path = root / row["extracted_path"] if row.get("extracted_path") else None
        if kind != "image" and (extracted_path is None or not extracted_path.exists()):
            cached = False
            text, chars, pages = _extract(kind, data, safe_name)
            extracted_path = root / "extracted" / f"{digest}.txt"
            _atomic_write(extracted_path, text.encode("utf-8"))
            db.execute(
                "UPDATE attachment_files SET extracted_path = ?, char_count = ?, page_count = ?, last_used_at = ? WHERE sha256 = ?",
                (str(extracted_path.relative_to(root)), chars, pages, _now(), digest),
            )
            row = db.query_one("SELECT * FROM attachment_files WHERE sha256 = ?", (digest,))
    else:
        original = root / "originals" / f"{digest}{ext}"
        if not original.exists():
            _atomic_write(original, data)
        text, chars, pages = _extract(kind, data, safe_name)
        extracted_rel: str | None = None
        if kind != "image":
            extracted = root / "extracted" / f"{digest}.txt"
            _atomic_write(extracted, text.encode("utf-8"))
            extracted_rel = str(extracted.relative_to(root))
        db.execute(
            """INSERT INTO attachment_files
               (sha256, filename, mime, size, kind, original_path, extracted_path,
                char_count, page_count, created_at, last_used_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                digest,
                safe_name,
                mime,
                len(data),
                kind,
                str(original.relative_to(root)),
                extracted_rel,
                chars,
                pages,
                _now(),
                _now(),
            ),
        )
        row = db.query_one("SELECT * FROM attachment_files WHERE sha256 = ?", (digest,))

    existing = db.query_one(
        "SELECT id FROM session_attachments WHERE session_id = ? AND sha256 = ?",
        (session_id, digest),
    )
    if existing:
        attachment_id = existing["id"]
    else:
        attachment_id = "att_" + uuid.uuid4().hex[:16]
        db.execute(
            "INSERT INTO session_attachments (id, session_id, sha256, created_at) VALUES (?, ?, ?, ?)",
            (attachment_id, session_id, digest, _now()),
        )
    db.execute(
        "UPDATE attachment_files SET last_used_at = ? WHERE sha256 = ?", (_now(), digest)
    )
    return view_of_row(db, root, session_id, row, attachment_id=attachment_id, cached=cached)


def _join_row(db: Database, session_id: str, attachment_id: str) -> dict[str, Any] | None:
    return db.query_one(
        """SELECT sa.id AS attachment_id, sa.session_id, af.*
           FROM session_attachments sa
           JOIN attachment_files af ON af.sha256 = sa.sha256
           WHERE sa.session_id = ? AND sa.id = ?""",
        (session_id, attachment_id),
    )


def list_session_attachments(db: Database, session_id: str) -> list[dict[str, Any]]:
    rows = db.query(
        """SELECT sa.id AS attachment_id, sa.session_id, af.*
           FROM session_attachments sa
           JOIN attachment_files af ON af.sha256 = sa.sha256
           WHERE sa.session_id = ?
           ORDER BY sa.created_at ASC""",
        (session_id,),
    )
    return [view_of_row(db, None, session_id, row) for row in rows]


def get_attachment(db: Database, session_id: str, attachment_id: str) -> dict[str, Any]:
    row = _join_row(db, session_id, attachment_id)
    if row is None:
        raise AttachmentError("E_ATTACHMENT_NOT_FOUND", "附件不存在或不属于当前会话")
    return row


def delete_session_attachment(db: Database, session_id: str, attachment_id: str) -> bool:
    row = _join_row(db, session_id, attachment_id)
    if row is None:
        return False
    db.execute("DELETE FROM session_attachments WHERE session_id = ? AND id = ?", (session_id, attachment_id))
    return True


def view_of_row(
    db: Database,
    root: str | Path | None,
    session_id: str,
    row: dict[str, Any],
    *,
    attachment_id: str | None = None,
    cached: bool = False,
) -> dict[str, Any]:
    kind = str(row.get("kind") or "text")
    chars = int(row.get("char_count") or 0)
    return {
        "attachment_id": attachment_id or row.get("attachment_id") or row.get("id"),
        "filename": row.get("filename") or "附件",
        "kind": kind,
        "mime": row.get("mime") or "application/octet-stream",
        "size": int(row.get("size") or 0),
        "char_count": chars,
        "page_count": int(row.get("page_count") or 0),
        "requires_confirmation": kind != "image" and chars > LARGE_TEXT_CHARS,
        "cached": bool(cached),
    }


def resolve_for_send(
    db: Database,
    root: str | Path,
    session_id: str,
    attachment_ids: Iterable[str],
    *,
    ack_ids: Iterable[str] = (),
) -> list[AttachmentInput]:
    ids = [str(item) for item in attachment_ids if str(item).strip()]
    if not ids:
        return []
    unique = list(dict.fromkeys(ids))
    rows: list[dict[str, Any]] = []
    for attachment_id in unique:
        row = _join_row(db, session_id, attachment_id)
        if row is None:
            raise AttachmentError("E_ATTACHMENT_NOT_FOUND", f"附件不存在或不属于当前会话：{attachment_id}")
        rows.append(row)

    text_rows = [row for row in rows if row.get("kind") != "image"]
    image_rows = [row for row in rows if row.get("kind") == "image"]
    if len(text_rows) > MAX_TEXT_ATTACHMENTS:
        raise AttachmentError("E_ATTACHMENT_LIMIT", "单条消息最多 5 个文本附件")
    if len(image_rows) > MAX_IMAGE_ATTACHMENTS:
        raise AttachmentError("E_ATTACHMENT_LIMIT", "单条消息最多 10 张图片")
    total = sum(int(row.get("size") or 0) for row in rows)
    if total > MAX_TOTAL_BYTES:
        raise AttachmentError("E_ATTACHMENT_SIZE", "单条消息的附件总大小不能超过 30 MB")

    ack = {str(item) for item in ack_ids}
    for row in text_rows:
        if int(row.get("char_count") or 0) > LARGE_TEXT_CHARS and str(row["attachment_id"]) not in ack:
            raise AttachmentError(
                "E_ATTACHMENT_CONFIRM",
                f"附件 {row.get('filename')} 提取出 {int(row.get('char_count') or 0)} 字，"
                f"超过 {LARGE_TEXT_CHARS} 字，请先确认是否加入模型。",
            )

    root = Path(root).resolve()
    inputs: list[AttachmentInput] = []
    for row in rows:
        kind = str(row.get("kind") or "text")
        if kind == "image":
            image_path = root / row["original_path"]
            if not image_path.exists():
                raise AttachmentError("E_ATTACHMENT_MISSING", f"附件文件已丢失：{row.get('filename')}")
            raw = image_path.read_bytes()
            encoded = base64.b64encode(raw).decode("ascii")
            inputs.append(
                AttachmentInput(
                    attachment_id=str(row["attachment_id"]),
                    filename=str(row.get("filename") or "图片"),
                    kind="image",
                    mime=str(row.get("mime") or "image/png"),
                    image_data_url=f"data:{row.get('mime') or 'image/png'};base64,{encoded}",
                    char_count=0,
                    page_count=0,
                )
            )
            continue
        text = ""
        extracted = row.get("extracted_path")
        path = root / extracted if extracted else None
        if path is None or not path.exists():
            raise AttachmentError(
                "E_ATTACHMENT_MISSING", f"附件提取文本已丢失：{row.get('filename')}"
            )
        text = path.read_text(encoding="utf-8")
        inputs.append(
            AttachmentInput(
                attachment_id=str(row["attachment_id"]),
                filename=str(row.get("filename") or "附件"),
                kind=kind,
                mime=str(row.get("mime") or "text/plain"),
                text=text,
                char_count=int(row.get("char_count") or len(text)),
                page_count=int(row.get("page_count") or 0),
            )
        )
    return inputs
