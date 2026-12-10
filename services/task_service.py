"""M420 任务查询、去重与创建（含写入审计）。"""
from __future__ import annotations

import hashlib
from datetime import date, datetime
from typing import Any
from uuid import uuid4

from repositories.db import Database

_PRIORITY_RANK = {"high": 0, "medium": 1, "low": 2}


def normalize_title(title: str) -> str:
    return " ".join((title or "").strip().lower().split())


def compute_dedup_key(title: str, course: str | None, due_date: str | None) -> str:
    raw = f"{normalize_title(title)}|{(course or '').strip()}|{due_date or ''}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def query_tasks(
    db: Database, status: str | None = None, course: str | None = None
) -> dict[str, Any]:
    """按状态/课程过滤；未完成优先、截止升序。"""
    sql = (
        "SELECT id, title, course, due_at, due_date, priority, status, source, "
        "plan_id, created_at FROM tasks WHERE user_id='local'"
    )
    params: list[Any] = []
    if status:
        sql += " AND status = ?"
        params.append(status)
    if course:
        sql += " AND course LIKE ?"
        params.append(f"%{course.strip()}%")
    sql += (
        " ORDER BY CASE status WHEN 'done' THEN 1 ELSE 0 END, "
        "COALESCE(due_date, '9999-12-31') ASC, id ASC"
    )
    rows = db.query(sql, params)
    today = date.today()
    for row in rows:
        if row.get("due_date"):
            row["days_left"] = (date.fromisoformat(str(row["due_date"])) - today).days
            row["overdue"] = row["days_left"] < 0 and row["status"] != "done"
        else:
            row["days_left"] = None
            row["overdue"] = False
    return {"tasks": rows, "count": len(rows)}


def find_duplicate(
    db: Database,
    title: str,
    course: str | None,
    due_date: str | None,
) -> dict[str, Any] | None:
    """应用层查重：dedup_key 命中，或同标题+课程+截止日。"""
    key = compute_dedup_key(title, course, due_date)
    row = db.query_one("SELECT * FROM tasks WHERE dedup_key = ?", [key])
    if row:
        return row
    return db.query_one(
        "SELECT * FROM tasks WHERE lower(trim(title)) = ? "
        "AND COALESCE(course,'') = ? AND COALESCE(due_date,'') = ?",
        [normalize_title(title), (course or "").strip(), due_date or ""],
    )


def create_task(
    db: Database,
    *,
    title: str,
    course: str | None = None,
    due_at: str | None = None,
    due_date: str | None = None,
    priority: str = "medium",
    plan_id: str | None = None,
    plan_hash: str | None = None,
    item_index: int | None = None,
    confirm_source: str = "user_text",
    confirmed_at: str | None = None,
    source: str = "agent",
) -> dict[str, Any]:
    """去重 → 插入 tasks → 写 write_audit；返回 {task_id, duplicate}。"""
    existing = find_duplicate(db, title, course, due_date)
    if existing is not None:
        return {"duplicate": True, "task_id": None, "existing_id": int(existing["id"])}

    now = datetime.now().astimezone().isoformat(timespec="seconds")
    dedup_key = compute_dedup_key(title, course, due_date)
    with db.transaction() as conn:
        cursor = conn.execute(
            "INSERT INTO tasks (title, course, due_at, due_date, priority, status, "
            "source, plan_id, dedup_key, user_id, created_at, updated_at) "
            "VALUES (?,?,?,?,?,'todo',?,?,?,'local',?,?)",
            [
                title.strip(),
                course,
                due_at,
                due_date,
                priority,
                source,
                plan_id,
                dedup_key,
                now,
                now,
            ],
        )
        task_id = int(cursor.lastrowid or 0)
        # 计划写入用 plan_id；手动单条写入生成一次性 plan_id，保证每条 task 都可追溯
        audit_plan_id = plan_id or f"manual-{uuid4().hex[:12]}"
        conn.execute(
            "INSERT INTO write_audit (plan_id, plan_hash, item_index, task_id, "
            "confirm_source, confirmed_at, created_at) VALUES (?,?,?,?,?,?,?)",
            [
                audit_plan_id,
                plan_hash or "",
                int(item_index) if item_index is not None else 0,
                task_id,
                confirm_source,
                confirmed_at or now,
                now,
            ],
        )
    return {"duplicate": False, "task_id": task_id, "task": _fetch(db, task_id)}


def set_status(db: Database, task_id: int, status: str) -> None:
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    db.execute("UPDATE tasks SET status=?, updated_at=? WHERE id=?", [status, now, task_id])


def _fetch(db: Database, task_id: int) -> dict[str, Any] | None:
    return db.query_one("SELECT * FROM tasks WHERE id = ?", [task_id])


def sort_tasks(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        tasks,
        key=lambda t: (
            t.get("status") == "done",
            t.get("due_date") or "9999-12-31",
            _PRIORITY_RANK.get(str(t.get("priority")), 9),
        ),
    )
