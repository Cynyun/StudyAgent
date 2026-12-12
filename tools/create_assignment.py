"""M331 create_assignment：新增课程作业；必须持有一次性确认。"""
from __future__ import annotations

from typing import Any

from observability.logger import log_event
from services.assignment_service import create_assignment as create_assignment_row
from tools.dates import parse_due_at
from tools.models import ToolContext, ToolError
from tools.registry import ToolSpec

SCHEMA = {
    "type": "object",
    "properties": {
        "course": {"type": "string", "minLength": 1, "maxLength": 40, "description": "课程名。"},
        "title": {"type": "string", "minLength": 1, "maxLength": 80, "description": "作业标题。"},
        "kind": {
            "type": "string",
            "enum": ["homework", "exam", "project"],
            "description": "作业类型，默认 homework。",
        },
        "due_at": {
            "type": "string",
            "minLength": 1,
            "description": "截止时间，ISO-8601 带时区，例如 2026-12-10T23:59:00+08:00。",
        },
        "est_minutes": {
            "type": "integer",
            "minimum": 1,
            "maximum": 1440,
            "description": "预计用时（分钟），可选。",
        },
    },
    "required": ["course", "title", "due_at"],
}

_GUIDE = (
    "这次新增尚未确认，已作为待确认项登记。请先把课程、标题、类型和截止时间告诉用户，"
    "等用户一次“确认”后系统会重放；不要要求用户逐条再确认。"
)


def handle(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    if ctx.approval is None or ctx.approval.plan_id != "":
        raise ToolError("E_NOT_APPROVED", _GUIDE)
    due_at, due_date = parse_due_at(args["due_at"], ctx.now())
    result = create_assignment_row(
        ctx.db,
        course=args["course"],
        title=args["title"],
        kind=args.get("kind") or "homework",
        due_at=due_at,
        due_date=due_date,
        est_minutes=args.get("est_minutes"),
        confirm_source=ctx.approval.source if ctx.approval else "user_text",
    )
    ctx.turn_mutations.append(
        {
            "tool": "create_assignment",
            "entity": "assignment",
            "entity_id": int(result["assignment_id"]),
        }
    )
    log_event("assignment_created", assignment_id=result["assignment_id"])
    return result


SPEC = ToolSpec(
    name="create_assignment",
    description=(
        "新增一条课程作业（课程、标题、类型、截止时间）。"
        "必须先向用户展示要新增的内容，得到明确确认后再调用；作业允许重复。"
    ),
    parameters=SCHEMA,
    handler=handle,
    write=True,
)
