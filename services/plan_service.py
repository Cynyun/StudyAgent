"""M430 计划编排：把作业截止日 + 每日可用时间排成可执行的条目列表。

只读、纯计算、不落库；结果交给 M610 闸门登记，由用户确认后才写任务。
设计约定：
- source="db"       条目的标题/课程/截止日来自数据库（唯一事实源）
- source="user"     条目受用户约束影响（每日预算、聚焦课程、排除的星期）
- source="assumption" 条目含模型/规则假设（如默认 45 分钟估时）
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from repositories.db import Database
from services.assignment_service import upcoming_assignments
from services.task_service import normalize_title

DEFAULT_EST_MINUTES = 45
_WEEKDAY_NAMES = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


def _priority_for(days_left: int) -> str:
    if days_left <= 2:
        return "high"
    if days_left <= 4:
        return "medium"
    return "low"


def _candidate_days(
    today: date, horizon_days: int, excluded: set[int]
) -> list[date]:
    days: list[date] = []
    for offset in range(horizon_days):
        day = today + timedelta(days=offset)
        if day.weekday() in excluded:
            continue
        days.append(day)
    return days


def build_plan(
    db: Database,
    *,
    today: date | None = None,
    budget_min_per_day: int = 120,
    horizon_days: int = 7,
    focus_courses: list[str] | None = None,
    exclude_weekdays: list[int] | None = None,
) -> dict[str, Any]:
    today = today or date.today()
    excluded = set(exclude_weekdays or [])
    assumptions: list[str] = []
    excluded_items: list[dict[str, str]] = []

    days = _candidate_days(today, horizon_days, excluded)
    if not days:
        return {
            "items": [],
            "assumptions": ["可安排的日期都被排除了，请放宽限制"],
            "excluded": [],
        }

    candidates = upcoming_assignments(db, today, horizon_days)
    existing = db.query(
        "SELECT title, course, due_date FROM tasks "
        "WHERE user_id='local' AND archived_at IS NULL"
    )
    existing_keys = {
        (normalize_title(str(row["title"])), str(row.get("course") or ""), str(row.get("due_date") or ""))
        for row in existing
    }

    focus = [c.strip().lower() for c in (focus_courses or []) if c and c.strip()]
    chosen: list[dict[str, Any]] = []
    for assignment in candidates:
        course = str(assignment["course"])
        title = str(assignment["title"])
        due_date = str(assignment["due_date"])
        if focus and not any(word in course.lower() for word in focus):
            excluded_items.append({"title": title, "reason": f"不在聚焦课程（{course}）内"})
            continue
        key = (normalize_title(title), course, due_date)
        if key in existing_keys:
            excluded_items.append({"title": title, "reason": "已有同名待办，避免重复创建"})
            continue
        est = assignment.get("est_minutes")
        if est is None:
            est = DEFAULT_EST_MINUTES
            assumptions.append(f"「{title}」没有估时，按 {DEFAULT_EST_MINUTES} 分钟估算")
        chosen.append(
            {
                "title": title,
                "course": course,
                "due_date": due_date,
                "est_minutes": int(est),
                "days_left": int(assignment.get("days_left") or 0),
                "kind": str(assignment.get("kind") or "homework"),
            }
        )

    if excluded:
        names = "、".join(_WEEKDAY_NAMES[i] for i in sorted(excluded) if 0 <= i <= 6)
        assumptions.append(f"按你的要求排除了：{names}")
    assumptions.append(f"每天最多安排 {budget_min_per_day} 分钟")

    remaining = {day: budget_min_per_day for day in days}
    items: list[dict[str, Any]] = []

    for entry in sorted(chosen, key=lambda e: (e["due_date"], -e["est_minutes"])):
        due = date.fromisoformat(entry["due_date"])
        usable = [d for d in days if d <= due]
        if not usable:
            usable = [d for d in days if d < due] or days[:1]
        target = next((d for d in usable if remaining[d] >= entry["est_minutes"]), None)
        allocated = entry["est_minutes"]
        if target is None:
            target = max(usable, key=lambda d: remaining[d])
            if remaining[target] <= 0:
                assumptions.append(
                    f"「{entry['title']}」在截止前没有足够时间，建议提前开始或减少其他安排"
                )
                allocated = min(entry["est_minutes"], 30)
            else:
                allocated = remaining[target]
                assumptions.append(
                    f"「{entry['title']}」需要 {entry['est_minutes']} 分钟，"
                    f"当天只能安排 {allocated} 分钟，建议分两次完成"
                )
        remaining[target] -= allocated
        days_left = (due - today).days
        items.append(
            {
                "index": len(items),
                "title": entry["title"],
                "course": entry["course"],
                "due_date": entry["due_date"],
                "day": target.isoformat(),
                "est_minutes": allocated,
                "priority": _priority_for(days_left),
                "source": "db",
            }
        )

    items.sort(key=lambda item: (item["day"], item["due_date"]))
    for index, item in enumerate(items):
        item["index"] = index

    if not items:
        assumptions.append("窗口内没有需要新建的待办")

    return {
        "items": items,
        "assumptions": assumptions,
        "excluded": excluded_items,
        "budget_min_per_day": budget_min_per_day,
        "horizon_days": horizon_days,
    }


def summarize(items: list[dict[str, Any]]) -> str:
    """给界面用的纯文本计划表（不含模型措辞）。"""
    if not items:
        return "（没有需要新建的条目）"
    lines = []
    for item in items:
        lines.append(
            f"{int(item['index']) + 1}. {item['day']} {item['title']}"
            f"（{item['course']}，{item['est_minutes']} 分钟，{item['priority']}，"
            f"截止 {item['due_date']}）"
        )
    return "\n".join(lines)
