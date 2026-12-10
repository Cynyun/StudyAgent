"""M361 draft_study_plan：只读生成学习计划草案，并登记到确认闸门。

不写数据库；返回的 plan_id 是用户确认时使用的唯一依据。
"""
from __future__ import annotations

from typing import Any

from services.plan_service import build_plan
from tools.models import ToolContext, ToolError
from tools.registry import ToolSpec

SCHEMA = {
    "type": "object",
    "properties": {
        "budget_min_per_day": {
            "type": "integer",
            "minimum": 30,
            "maximum": 600,
            "description": "用户每天能用于学习的时间（分钟），例如每天 2 小时填 120。默认 120。",
        },
        "horizon_days": {
            "type": "integer",
            "minimum": 1,
            "maximum": 14,
            "description": "计划覆盖未来多少天，默认 7。",
        },
        "focus_courses": {
            "type": "array",
            "items": {"type": "string", "maxLength": 40},
            "description": "只排这些课程的计划；不填表示全部课程。",
        },
        "exclude_weekdays": {
            "type": "array",
            "items": {"type": "integer", "minimum": 0, "maximum": 6},
            "description": "不安排学习的星期，0=周一 … 6=周日。用户说“周六没空”就填 [5]。",
        },
    },
    "required": [],
}


def handle(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    result = build_plan(
        ctx.db,
        today=ctx.today,
        budget_min_per_day=int(args.get("budget_min_per_day") or 120),
        horizon_days=int(args.get("horizon_days") or 7),
        focus_courses=args.get("focus_courses"),
        exclude_weekdays=args.get("exclude_weekdays"),
    )
    items = result["items"]
    if not items:
        return {
            "plan_id": None,
            "plan_hash": None,
            "items": [],
            "assumptions": result["assumptions"],
            "excluded": result["excluded"],
            "count": 0,
        }

    draft = ctx.gate.propose(
        items, budget=int(args.get("budget_min_per_day") or 120),
        horizon=int(args.get("horizon_days") or 7),
    )
    from observability.logger import log_event

    log_event(
        "plan_drafted",
        plan_id=draft.plan_id,
        items=len(draft.items),
        budget=draft.budget,
        horizon=draft.horizon,
    )
    return {
        "plan_id": draft.plan_id,
        "plan_hash": draft.plan_hash,
        "items": draft.items,
        "assumptions": result["assumptions"],
        "excluded": result["excluded"],
        "count": len(draft.items),
    }


SPEC = ToolSpec(
    name="draft_study_plan",
    description=(
        "根据数据库里的作业截止日期和用户每天可用时间，生成一份学习计划草案（只读，不写库，不创建待办）。"
        "返回 plan_id 与逐条建议；必须先把这份计划完整展示给用户，"
        "用户明确确认后才能用 create_task 逐条写入。"
    ),
    parameters=SCHEMA,
    handler=handle,
)
