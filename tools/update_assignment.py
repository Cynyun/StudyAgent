"""M332 update_assignment：修改一条作业；必须持有一次性确认。"""
from __future__ import annotations

from typing import Any

from observability.logger import log_event
from services.assignment_service import (
    query_assignments,
    update_assignment as update_assignment_row,
)
from tools.dates import parse_due_at
from tools.models import ToolContext, ToolError
from tools.registry import ToolSpec

SCHEMA = {
    "type": "object",
    "properties": {
        "assignment_id": {
            "type": "integer",
            "minimum": 1,
            "description": "要修改的作业编号。",
        },
        "course": {"type": "string", "minLength": 1, "maxLength": 40, "description": "新课程名。"},
        "title": {"type": "string", "minLength": 1, "maxLength": 80, "description": "新标题。"},
        "kind": {
            "type": "string",
            "enum": ["homework", "exam", "project"],
            "description": "新作业类型。",
        },
        "due_at": {
            "type": "string",
            "minLength": 1,
            "description": "新截止时间，ISO-8601 带时区，例如 2026-12-10T23:59:00+08:00。",
        },
        "est_minutes": {
            "type": "integer",
            "minimum": 1,
            "maximum": 1440,
            "description": "新的预计用时（分钟）。",
        },
    },
    "required": ["assignment_id"],
}

_GUIDE = (
    "这次修改尚未确认，已作为待确认项登记。请先把“当前值 → 新值”展示给用户，"
    "等用户一次“确认”后系统会重放；不要要求用户逐条再确认。"
)


def handle(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    assignment_id = int(args["assignment_id"])
    current = query_assignments(ctx.db, assignment_id=assignment_id, today=ctx.today)
    if not current["assignments"]:
        raise ToolError(
            "E_NOT_FOUND", f"没有找到编号为 {assignment_id} 的作业", "assignment_id"
        )
    if ctx.approval is None or ctx.approval.plan_id != "":
        raise ToolError("E_NOT_APPROVED", _GUIDE)
    fields: dict[str, Any] = {}
    for key in ("course", "title", "kind", "est_minutes"):
        if key in args:
            fields[key] = args[key]
    if "due_at" in args:
        due_at, due_date = parse_due_at(args["due_at"], ctx.now())
        fields["due_at"] = due_at
        fields["due_date"] = due_date
    if not fields:
        raise ToolError("E_VALIDATION", "至少要提供一个要修改的字段", "fields")

    result = update_assignment_row(
        ctx.db,
        assignment_id,
        fields,
        confirm_source=ctx.approval.source if ctx.approval else "user_text",
    )
    if result is None:
        raise ToolError(
            "E_NOT_FOUND", f"没有找到编号为 {assignment_id} 的作业", "assignment_id"
        )
    if not result.get("changed"):
        return {
            "assignment_id": assignment_id,
            "changed": False,
            "assignment": result["after"],
        }
    ctx.turn_mutations.append(
        {"tool": "update_assignment", "entity": "assignment", "entity_id": assignment_id}
    )
    log_event("assignment_updated", assignment_id=assignment_id, fields=sorted(fields))
    return {
        "assignment_id": assignment_id,
        "changed": True,
        "before": result["before"],
        "after": result["after"],
    }


SPEC = ToolSpec(
    name="update_assignment",
    description=(
        "修改一条已有作业的课程、标题、类型、截止时间或预计用时。"
        "必须先向用户展示“当前值 → 新值”，得到明确确认后再调用；一次确认只改这一条。"
    ),
    parameters=SCHEMA,
    handler=handle,
    write=True,
)
