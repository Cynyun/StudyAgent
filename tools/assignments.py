"""M330 get_assignments：只读查询课程作业与截止日期。"""
from __future__ import annotations

from datetime import date
from typing import Any

from agent.timeparse import parse_date
from services.assignment_service import query_assignments
from tools.models import ToolContext, ToolError
from tools.registry import ToolSpec

SCHEMA = {
    "type": "object",
    "properties": {
        "course": {
            "type": "string",
            "maxLength": 40,
            "description": "课程名关键词，模糊匹配，如“高等数学”。不填表示全部课程。",
        },
        "due_before": {
            "type": "string",
            "description": "只查这个日期（含）之前到期的作业，格式 YYYY-MM-DD，例如 2026-12-10。",
        },
    },
    "required": [],
}


def _parse_due_before(raw: str | None, today: date) -> date | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(raw.strip())
    except ValueError:
        parsed = parse_date(raw, today)
        if parsed is None:
            raise ToolError(
                "E_VALIDATION",
                f"看不懂日期“{raw}”，请用 YYYY-MM-DD 格式",
                "due_before",
            )
        return parsed


def handle(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    due_before = _parse_due_before(args.get("due_before"), ctx.today)
    result = query_assignments(
        ctx.db,
        course=args.get("course"),
        due_before=due_before,
        today=ctx.today,
    )
    return result


SPEC = ToolSpec(
    name="get_assignments",
    description=(
        "查询课程作业及其截止日期（数据来自数据库，只读）。"
        "可按课程名关键词或截止日期上限过滤，结果按截止日升序。"
    ),
    parameters=SCHEMA,
    handler=handle,
)
