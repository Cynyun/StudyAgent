"""M351 update_task：修改一条待办；必须持有一次性确认。"""
from __future__ import annotations

from typing import Any

from observability.logger import log_event
from services.task_service import query_tasks, update_task as update_task_row
from tools.dates import parse_due_at
from tools.models import ToolContext, ToolError
from tools.registry import ToolSpec

SCHEMA = {
    "type": "object",
    "properties": {
        "task_id": {"type": "integer", "minimum": 1, "description": "要修改的任务编号。"},
        "title": {"type": "string", "minLength": 1, "maxLength": 80, "description": "新标题。"},
        "course": {"type": "string", "maxLength": 40, "description": "新课程，可空字符串。"},
        "due_at": {
            "type": "string",
            "minLength": 1,
            "description": "新截止时间，ISO-8601 带时区，例如 2026-12-10T23:59:00+08:00。",
        },
        "priority": {
            "type": "string",
            "enum": ["low", "medium", "high"],
            "description": "新优先级。",
        },
        "status": {
            "type": "string",
            "enum": ["todo", "doing", "done"],
            "description": "新状态。",
        },
    },
    "required": ["task_id"],
}

_GUIDE = (
    "这次修改尚未确认，已作为待确认项登记。请先把“当前值 → 新值”列给用户，"
    "等用户一次“确认”后系统会重放；不要要求用户逐条再确认。"
)


def _require_manual_approval(ctx: ToolContext) -> None:
    if ctx.approval is None or ctx.approval.plan_id != "":
        raise ToolError("E_NOT_APPROVED", _GUIDE)


def handle(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    task_id = int(args["task_id"])
    current = query_tasks(ctx.db, task_id=task_id)
    if not current["tasks"]:
        raise ToolError("E_NOT_FOUND", f"没有找到编号为 {task_id} 的任务", "task_id")
    _require_manual_approval(ctx)
    fields: dict[str, Any] = {}
    for key in ("title", "course", "priority", "status"):
        if key in args:
            fields[key] = args[key]
    if "due_at" in args:
        due_at, due_date = parse_due_at(args["due_at"], ctx.now())
        fields["due_at"] = due_at
        fields["due_date"] = due_date
    if not fields:
        raise ToolError("E_VALIDATION", "至少要提供一个要修改的字段", "fields")

    result = update_task_row(
        ctx.db,
        task_id,
        fields,
        confirm_source=ctx.approval.source if ctx.approval else "user_text",
    )
    if result is None:
        raise ToolError(
            "E_NOT_FOUND", f"没有找到编号为 {args['task_id']} 的任务", "task_id"
        )
    if result.get("duplicate"):
        raise ToolError(
            "E_DUPLICATE",
            f"修改后会与任务 #{result['existing_id']} 重复，请换一个标题或截止日期",
            "title",
        )
    if not result.get("changed"):
        return {"task_id": int(args["task_id"]), "changed": False, "task": result["after"]}

    ctx.turn_mutations.append(
        {"tool": "update_task", "entity": "task", "entity_id": int(args["task_id"])}
    )
    log_event("task_updated", task_id=int(args["task_id"]), fields=sorted(fields))
    return {
        "task_id": int(args["task_id"]),
        "changed": True,
        "before": result["before"],
        "after": result["after"],
    }


SPEC = ToolSpec(
    name="update_task",
    description=(
        "修改一条已有待办的标题、课程、截止时间、优先级或状态。"
        "必须先向用户展示“当前值 → 新值”，得到明确确认后再调用；"
        "一次确认只允许修改这一条。"
    ),
    parameters=SCHEMA,
    handler=handle,
    write=True,
)
