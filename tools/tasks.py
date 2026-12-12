"""M340 get_tasks：只读查询待办及完成状态。"""
from __future__ import annotations

from typing import Any

from services.task_service import query_tasks
from tools.models import ToolContext, ToolError
from tools.registry import ToolSpec

SCHEMA = {
    "type": "object",
    "properties": {
        "status": {
            "type": "string",
            "enum": ["todo", "doing", "done"],
            "description": "按状态过滤：todo 未开始、doing 进行中、done 已完成。不填表示全部。",
        },
        "course": {
            "type": "string",
            "maxLength": 40,
            "description": "课程名关键词，模糊匹配。不填表示全部课程。",
        },
        "task_id": {
            "type": "integer",
            "minimum": 1,
            "description": "只查某一条任务，例如 12；用于更新前核对当前值。",
        },
    },
    "required": [],
}


def handle(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    task_id = args.get("task_id")
    result = query_tasks(
        ctx.db,
        status=args.get("status"),
        course=args.get("course"),
        task_id=task_id,
    )
    if task_id is not None and not result["tasks"]:
        raise ToolError("E_NOT_FOUND", f"没有找到编号为 {task_id} 的任务", "task_id")
    return result


SPEC = ToolSpec(
    name="get_tasks",
    description=(
        "查询用户已有的待办任务及完成情况（数据来自数据库，只读）。"
        "可按状态/课程过滤，也可用 task_id 查单条。变更前先用它核对当前值。"
    ),
    parameters=SCHEMA,
    handler=handle,
)
