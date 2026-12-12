"""M410 作业查询规则：按课程/截止日筛选、按紧急度排序。"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from repositories.db import Database
from services.change_service import record_change

_SELECT = (
    "SELECT id, course, title, kind, due_at, due_date, est_minutes "
    "FROM assignments WHERE user_id = 'local' AND archived_at IS NULL"
)


def _with_flags(rows: list[dict[str, Any]], today: date) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        due = date.fromisoformat(str(item["due_date"]))
        item["days_left"] = (due - today).days
        item["overdue"] = due < today
        result.append(item)
    return result


def query_assignments(
    db: Database,
    course: str | None = None,
    due_before: date | None = None,
    today: date | None = None,
    include_overdue: bool = True,
    assignment_id: int | None = None,
) -> dict[str, Any]:
    """返回 {assignments, count}；过滤条件为空表示不过滤。"""
    today = today or date.today()
    sql = _SELECT
    params: list[Any] = []
    if assignment_id is not None:
        sql += " AND id = ?"
        params.append(int(assignment_id))
    if course:
        sql += " AND course LIKE ?"
        params.append(f"%{course.strip()}%")
    if due_before is not None:
        sql += " AND due_date <= ?"
        params.append(due_before.isoformat())
    if not include_overdue:
        sql += " AND due_date >= ?"
        params.append(today.isoformat())
    sql += " ORDER BY due_date ASC, id ASC"
    rows = _with_flags(db.query(sql, params), today)
    return {"assignments": rows, "count": len(rows)}


def upcoming_assignments(
    db: Database, today: date, horizon_days: int = 7
) -> list[dict[str, Any]]:
    """计划器候选：未过期且截止日在窗口内的作业。"""
    end = today.toordinal() + horizon_days
    rows = db.query(_SELECT + " ORDER BY due_date ASC, id ASC")
    picked = []
    for item in _with_flags(rows, today):
        due = date.fromisoformat(str(item["due_date"]))
        if due < today:
            continue
        if due.toordinal() > end:
            continue
        picked.append(item)
    return picked


def _active(db: Database, assignment_id: int) -> dict[str, Any] | None:
    return db.query_one(
        "SELECT * FROM assignments WHERE id=? AND user_id='local' AND archived_at IS NULL",
        [int(assignment_id)],
    )


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def create_assignment(
    db: Database,
    *,
    course: str,
    title: str,
    kind: str,
    due_at: str,
    due_date: str,
    est_minutes: int | None = None,
    confirm_source: str = "user_text",
) -> dict[str, Any]:
    """新建作业；作业允许重复，不做唯一约束。"""
    now = _now()
    with db.transaction() as conn:
        cursor = conn.execute(
            "INSERT INTO assignments (course, title, kind, due_at, due_date, "
            "est_minutes, user_id, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,'local',?,?)",
            [course.strip(), title.strip(), kind, due_at, due_date, est_minutes, now, now],
        )
        assignment_id = int(cursor.lastrowid or 0)
        after = _active(db, assignment_id)
        record_change(
            db,
            entity_type="assignment",
            entity_id=assignment_id,
            action="create",
            before=None,
            after=after,
            confirm_source=confirm_source,
        )
    return {"assignment_id": assignment_id, "assignment": after}


def update_assignment(
    db: Database,
    assignment_id: int,
    fields: dict[str, Any],
    *,
    confirm_source: str = "user_text",
) -> dict[str, Any] | None:
    """按字段更新作业；返回 {before,after}，不存在返回 None。"""
    before = _active(db, assignment_id)
    if before is None:
        return None
    allowed = {"course", "title", "kind", "due_at", "due_date", "est_minutes"}
    updates = {k: v for k, v in fields.items() if k in allowed and v is not None}
    if not updates:
        return {"before": before, "after": before, "changed": False}
    if "due_at" in updates and "due_date" not in updates:
        raise ValueError("due_at 更新必须同时提供 due_date")
    now = _now()
    assignments = ", ".join(f"{key}=?" for key in updates)
    with db.transaction() as conn:
        conn.execute(
            f"UPDATE assignments SET {assignments}, updated_at=? WHERE id=?",
            [*updates.values(), now, int(assignment_id)],
        )
        after = _active(db, assignment_id)
        record_change(
            db,
            entity_type="assignment",
            entity_id=int(assignment_id),
            action="update",
            before=before,
            after=after,
            confirm_source=confirm_source,
        )
    return {"before": before, "after": after, "changed": True}


def archive_assignment(
    db: Database,
    assignment_id: int,
    *,
    confirm_source: str = "user_text",
) -> dict[str, Any] | None:
    """软删除作业：写 archived_at，保留行和审计。"""
    before = _active(db, assignment_id)
    if before is None:
        return None
    now = _now()
    with db.transaction() as conn:
        conn.execute(
            "UPDATE assignments SET archived_at=?, updated_at=? WHERE id=?",
            [now, now, int(assignment_id)],
        )
        record_change(
            db,
            entity_type="assignment",
            entity_id=int(assignment_id),
            action="delete",
            before=before,
            after=None,
            confirm_source=confirm_source,
        )
    return {"assignment_id": int(assignment_id), "deleted": True, "archived_at": now}


def course_names(db: Database) -> list[str]:
    rows = db.query(
        "SELECT DISTINCT course FROM assignments WHERE user_id='local' "
        "AND archived_at IS NULL ORDER BY course"
    )
    return [str(row["course"]) for row in rows]
