"""M410 作业查询规则：按课程/截止日筛选、按紧急度排序。"""
from __future__ import annotations

from datetime import date
from typing import Any

from repositories.db import Database

_SELECT = (
    "SELECT id, course, title, kind, due_at, due_date, est_minutes "
    "FROM assignments WHERE user_id = 'local'"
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
) -> dict[str, Any]:
    """返回 {assignments, count}；过滤条件为空表示不过滤。"""
    today = today or date.today()
    sql = _SELECT
    params: list[Any] = []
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


def course_names(db: Database) -> list[str]:
    rows = db.query(
        "SELECT DISTINCT course FROM assignments WHERE user_id='local' ORDER BY course"
    )
    return [str(row["course"]) for row in rows]
