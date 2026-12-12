"""M531 Web 历史仓库：只读写 web_sessions，不碰业务表。

历史是只读快照：保存脱敏后的 transcript（用户/助手消息、工具事件、计划卡），
不保存系统提示词、工具入参 JSON 或 API Key。服务重启后仍可浏览。
"""
from __future__ import annotations

import json
from typing import Any

from repositories.db import Database

MAX_TRANSCRIPT_CHARS = 300_000


def _safe_text(value: Any, limit: int = 200) -> str:
    text = str(value or "").strip()
    return text if len(text) <= limit else text[:limit] + "…"


def upsert(
    db: Database,
    *,
    session_id: str,
    title: str,
    preview: str | None,
    created_at: str,
    last_active: str,
    message_count: int,
    created_tasks: int,
    transcript: list[dict[str, Any]],
) -> None:
    """写入/更新一条历史快照；失败由调用方决定是否忽略，不影响对话。"""
    trimmed = list(transcript)
    payload = json.dumps(trimmed, ensure_ascii=False, separators=(",", ":"))
    # 超长时从最旧的消息开始丢弃，保证写入的始终是合法 JSON。
    while len(trimmed) > 1 and len(payload) > MAX_TRANSCRIPT_CHARS:
        trimmed = trimmed[1:]
        payload = json.dumps(trimmed, ensure_ascii=False, separators=(",", ":"))
    if len(payload) > MAX_TRANSCRIPT_CHARS:
        payload = "[]"
    db.execute(
        "INSERT INTO web_sessions "
        "(session_id, title, preview, created_at, last_active, message_count, "
        " created_tasks, transcript_json, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(session_id) DO UPDATE SET "
        " title=excluded.title, preview=excluded.preview, last_active=excluded.last_active, "
        " message_count=excluded.message_count, created_tasks=excluded.created_tasks, "
        " transcript_json=excluded.transcript_json, updated_at=excluded.updated_at",
        (
            session_id,
            _safe_text(title, 80) or "历史对话",
            _safe_text(preview, 120),
            created_at,
            last_active,
            int(message_count),
            int(created_tasks),
            payload,
            last_active,
        ),
    )


def list_sessions(db: Database, limit: int = 8) -> list[dict[str, Any]]:
    safe_limit = max(1, min(int(limit or 8), 50))
    rows = db.query(
        "SELECT session_id, title, preview, created_at, last_active, "
        "message_count, created_tasks FROM web_sessions "
        "ORDER BY last_active DESC LIMIT ?",
        (safe_limit,),
    )
    return [
        {
            "session_id": str(row["session_id"]),
            "title": str(row["title"]),
            "preview": row.get("preview"),
            "created_at": row.get("created_at"),
            "last_active": row.get("last_active"),
            "message_count": int(row.get("message_count") or 0),
            "created_tasks": int(row.get("created_tasks") or 0),
        }
        for row in rows
    ]


def get_session(db: Database, session_id: str) -> dict[str, Any] | None:
    row = db.query_one(
        "SELECT session_id, title, preview, created_at, last_active, "
        "message_count, created_tasks, transcript_json FROM web_sessions "
        "WHERE session_id = ?",
        (session_id,),
    )
    if row is None:
        return None
    try:
        transcript = json.loads(row.get("transcript_json") or "[]")
    except json.JSONDecodeError:
        transcript = []
    return {
        "session_id": str(row["session_id"]),
        "title": str(row["title"]),
        "preview": row.get("preview"),
        "created_at": row.get("created_at"),
        "last_active": row.get("last_active"),
        "message_count": int(row.get("message_count") or 0),
        "created_tasks": int(row.get("created_tasks") or 0),
        "messages": transcript if isinstance(transcript, list) else [],
    }


def overview(db: Database, limit: int = 5) -> dict[str, Any]:
    safe_limit = max(1, min(int(limit or 5), 20))
    assignments = int(
        db.scalar("SELECT COUNT(*) FROM assignments WHERE archived_at IS NULL") or 0
    )
    open_tasks = int(
        db.scalar(
            "SELECT COUNT(*) FROM tasks WHERE status IN ('todo','doing') "
            "AND archived_at IS NULL"
        )
        or 0
    )
    done_tasks = int(
        db.scalar("SELECT COUNT(*) FROM tasks WHERE status = 'done' AND archived_at IS NULL")
        or 0
    )
    rows = db.query(
        "SELECT id, title, course, due_date, status, priority, created_at FROM tasks "
        "WHERE archived_at IS NULL ORDER BY created_at DESC, id DESC LIMIT ?",
        (safe_limit,),
    )
    return {
        "stats": {
            "assignments": assignments,
            "open_tasks": open_tasks,
            "done_tasks": done_tasks,
        },
        "recent_tasks": [
            {
                "task_id": int(row["id"]),
                "title": row.get("title"),
                "course": row.get("course"),
                "due_date": row.get("due_date"),
                "status": row.get("status"),
                "priority": row.get("priority"),
            }
            for row in rows
        ],
    }


def delete(db: Database, session_id: str) -> bool:
    exists = db.query_one("SELECT 1 FROM web_sessions WHERE session_id = ?", (session_id,))
    if exists is None:
        return False
    db.execute("DELETE FROM web_sessions WHERE session_id = ?", (session_id,))
    return True
