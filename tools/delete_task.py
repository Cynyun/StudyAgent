"""M352 delete_task：软删除一条待办；必须持一次性确认。"""
from __future__ import annotations

from typing import Any

from observability.logger import log_event
from services.task_service import archive_task, query_tasks
from tools.models import ToolContext, ToolError
from tools.registry import ToolSpec

SCHEMA = {
    "type": "object",
    "properties": {
        "task_id": {"type": "integer", "minimum": 1, "description": "要删除的任务编号。"}
    },
    "required": ["task_id"],
}

_GUIDE = (
    "删除是不可逆操作，需要你在界面上点击“确认删除”或在对话中明确回复“确认删除”；"
    "只说“确认/好的”我不会删除。"
)


def handle(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    task_id = int(args["task_id"])
    current = query_tasks(ctx.db, task_id=task_id)
    if not current["tasks"]:
        raise ToolError("E_NOT_FOUND", f"没有找到编号为 {task_id} 的任务", "task_id")
    if ctx.approval is None or ctx.approval.plan_id != "":
        raise ToolError("E_NOT_APPROVED", _GUIDE)
    result = archive_task(
        ctx.db, task_id, confirm_source=ctx.approval.source if ctx.approval else "user_text"
    )
    if result is None:
        raise ToolError("E_NOT_FOUND", f"没有找到编号为 {task_id} 的任务", "task_id")
    ctx.turn_mutations.append(
        {"tool": "delete_task", "entity": "task", "entity_id": task_id}
    )
    log_event("task_deleted", task_id=task_id)
    return result


SPEC = ToolSpec(
    name="delete_task",
    description=(
        "软删除一条待办（数据库中标记归档，默认查询不再显示）。"
        "必须先向用户展示要删除的任务，并等待用户明确回复“确认删除”。"
    ),
    parameters=SCHEMA,
    handler=handle,
    write=True,
)
