"""M333 delete_assignment：软删除一条作业；必须持一次性确认。"""
from __future__ import annotations

from typing import Any

from observability.logger import log_event
from services.assignment_service import archive_assignment, query_assignments
from tools.models import ToolContext, ToolError
from tools.registry import ToolSpec

SCHEMA = {
    "type": "object",
    "properties": {
        "assignment_id": {
            "type": "integer",
            "minimum": 1,
            "description": "要删除的作业编号。",
        }
    },
    "required": ["assignment_id"],
}

_GUIDE = (
    "删除是不可逆操作，需要你在界面上点击“确认删除”或在对话中明确回复“确认删除”；"
    "只说“确认/好的”我不会删除。"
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
    result = archive_assignment(
        ctx.db,
        assignment_id,
        confirm_source=ctx.approval.source if ctx.approval else "user_text",
    )
    if result is None:
        raise ToolError(
            "E_NOT_FOUND", f"没有找到编号为 {assignment_id} 的作业", "assignment_id"
        )
    ctx.turn_mutations.append(
        {"tool": "delete_assignment", "entity": "assignment", "entity_id": assignment_id}
    )
    log_event("assignment_deleted", assignment_id=assignment_id)
    return result


SPEC = ToolSpec(
    name="delete_assignment",
    description=(
        "软删除一条作业（数据库中标记归档，默认查询不再显示）。"
        "必须先向用户展示要删除的作业，并等待用户明确回复“确认删除”。"
    ),
    parameters=SCHEMA,
    handler=handle,
    write=True,
)
