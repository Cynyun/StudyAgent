"""M340 get_tasks：只读查询待办及完成状态。"""
from __future__ import annotations

from typing import Any

from services.task_service import query_tasks
from tools.models import ToolContext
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
    },
    "required": [],
}


def handle(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    return query_tasks(ctx.db, status=args.get("status"), course=args.get("course"))


SPEC = ToolSpec(
    name="get_tasks",
    description=(
        "查询用户已有的待办任务及完成情况（数据来自数据库，只读）。"
        "用于避免重复建议已完成或已创建的任务。"
    ),
    parameters=SCHEMA,
    handler=handle,
)
