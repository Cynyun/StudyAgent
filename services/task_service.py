"""M420 任务查询、去重与创建（含写入审计）。"""
from __future__ import annotations

import hashlib
from datetime import date, datetime
from typing import Any
from uuid import uuid4

from repositories.db import Database
from services.change_service import record_change

_PRIORITY_RANK = {"high": 0, "medium": 1, "low": 2}


def normalize_title(title: str) -> str:
    return " ".join((title or "").strip().lower().split())


def compute_dedup_key(title: str, course: str | None, due_date: str | None) -> str:
    raw = f"{normalize_title(title)}|{(course or '').strip()}|{due_date or ''}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def query_tasks(
    db: Database,
    status: str | None = None,
    course: str | None = None,
    task_id: int | None = None,
) -> dict[str, Any]:
    """按状态/课程/ID 过滤；未完成优先、截止升序。"""
    sql = (
        "SELECT id, title, course, due_at, due_date, priority, status, source, "
        "plan_id, created_at, updated_at FROM tasks "
        "WHERE user_id='local' AND archived_at IS NULL"
    )
    params: list[Any] = []
    if task_id is not None:
        sql += " AND id = ?"
        params.append(int(task_id))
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
    row = db.query_one(
        "SELECT * FROM tasks WHERE dedup_key = ? AND archived_at IS NULL", [key]
    )
    if row:
        return row
    return db.query_one(
        "SELECT * FROM tasks WHERE lower(trim(title)) = ? "
        "AND COALESCE(course,'') = ? AND COALESCE(due_date,'') = ? "
        "AND archived_at IS NULL",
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
        after = _fetch(db, task_id)
        record_change(
            db,
            entity_type="task",
            entity_id=task_id,
            action="create",
            before=None,
            after=after,
            confirm_source=confirm_source,
            change_id=audit_plan_id,
        )
    return {"duplicate": False, "task_id": task_id, "task": after}


def update_task(
    db: Database,
    task_id: int,
    fields: dict[str, Any],
    *,
    confirm_source: str = "user_text",
) -> dict[str, Any] | None:
    """按字段更新任务；返回 {before,after,changed,duplicate}。"""
    before = _fetch(db, task_id)
    if before is None:
        return None
    allowed = {"title", "course", "due_at", "due_date", "priority", "status"}
    updates = {k: v for k, v in fields.items() if k in allowed and v is not None}
    if not updates:
        return {"before": before, "after": before, "changed": False}

    title = str(updates.get("title", before["title"]))
    course = updates.get("course", before.get("course"))
    due_date = updates.get("due_date", before.get("due_date"))
    new_key = compute_dedup_key(title, course, due_date)
    other = db.query_one(
        "SELECT id FROM tasks WHERE dedup_key=? AND id<>? AND archived_at IS NULL",
        [new_key, int(task_id)],
    )
    if other is not None:
        return {
            "before": before,
            "after": before,
            "changed": False,
            "duplicate": True,
            "existing_id": int(other["id"]),
        }

    now = datetime.now().astimezone().isoformat(timespec="seconds")
    assignments = ", ".join(f"{key}=?" for key in updates)
    with db.transaction() as conn:
        conn.execute(
            f"UPDATE tasks SET {assignments}, dedup_key=?, updated_at=? WHERE id=?",
            [*updates.values(), new_key, now, int(task_id)],
        )
        after = _fetch(db, task_id)
        record_change(
            db,
            entity_type="task",
            entity_id=int(task_id),
            action="update",
            before=before,
            after=after,
            confirm_source=confirm_source,
        )
    return {"before": before, "after": after, "changed": True}


def archive_task(
    db: Database,
    task_id: int,
    *,
    confirm_source: str = "user_text",
) -> dict[str, Any] | None:
    """软删除任务：写 archived_at，并释放 dedup_key 供以后重建同名任务。"""
    before = _fetch(db, task_id)
    if before is None:
        return None
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    with db.transaction() as conn:
        conn.execute(
            "UPDATE tasks SET archived_at=?, updated_at=?, "
            "dedup_key=dedup_key || ':archived:' || id WHERE id=?",
            [now, now, int(task_id)],
        )
        record_change(
            db,
            entity_type="task",
            entity_id=int(task_id),
            action="delete",
            before=before,
            after=None,
            confirm_source=confirm_source,
        )
    return {"task_id": int(task_id), "deleted": True, "archived_at": now}


def set_status(db: Database, task_id: int, status: str) -> None:
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    db.execute(
        "UPDATE tasks SET status=?, updated_at=? WHERE id=? AND archived_at IS NULL",
        [status, now, int(task_id)],
    )


def _fetch(db: Database, task_id: int) -> dict[str, Any] | None:
    return db.query_one(
        "SELECT * FROM tasks WHERE id=? AND archived_at IS NULL", [int(task_id)]
    )


def sort_tasks(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        tasks,
        key=lambda t: (
            t.get("status") == "done",
            t.get("due_date") or "9999-12-31",
            _PRIORITY_RANK.get(str(t.get("priority")), 9),
        ),
    )
