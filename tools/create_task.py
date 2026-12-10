"""M350 create_task：唯一写工具。必须持一次性凭证，逐条幂等写入。"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from safety.confirmation import GateError
from safety.policy import Policy
from services.task_service import create_task as create_task_row
from tools.models import ToolContext, ToolError
from tools.registry import ToolSpec

SCHEMA = {
    "type": "object",
    "properties": {
        "title": {
            "type": "string",
            "minLength": 1,
            "maxLength": 80,
            "description": "待办标题，1-80 字。",
        },
        "course": {"type": "string", "maxLength": 40, "description": "所属课程，可空。"},
        "due_at": {
            "type": "string",
            "description": "截止时间，ISO-8601 带时区，例如 2026-12-10T23:59:00+08:00，必须晚于当前时间。",
        },
        "priority": {
            "type": "string",
            "enum": ["low", "medium", "high"],
            "description": "优先级，默认 medium。",
        },
        "plan_id": {
            "type": "string",
            "description": "来自 draft_study_plan 的 plan_id；按计划逐条创建时必填。",
        },
        "item_index": {
            "type": "integer",
            "minimum": 0,
            "description": "该条目在计划中的序号（从 0 开始），按计划创建时必填。",
        },
    },
    "required": ["title"],
}

_GUIDE_NO_APPROVAL = (
    "还没有得到你的确认，我不会写入。请先把计划展示给用户，"
    "等用户明确说“确认”之后再调用我。"
)


def _parse_due_at(raw: str | None, now: datetime) -> tuple[str | None, str | None]:
    if not raw:
        return None, None
    text = raw.strip()
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise ToolError(
            "E_VALIDATION",
            f"看不懂时间“{raw}”，请用 ISO-8601 格式，例如 2026-12-10T23:59:00+08:00",
            "due_at",
        )
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=now.tzinfo)
    return parsed.isoformat(timespec="seconds"), parsed.date().isoformat()


def handle(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    plan_id = args.get("plan_id")
    item_index = args.get("item_index")

    if ctx.approval is None:
        raise ToolError("E_NOT_APPROVED", _GUIDE_NO_APPROVAL)

    now = ctx.now()
    due_at, due_date = _parse_due_at(args.get("due_at"), now)
    priority = args.get("priority") or "medium"

    due_dt = datetime.fromisoformat(due_at) if due_at else None
    violation = Policy().check_write(args["title"], args.get("course"), due_dt, now)
    if violation is not None:
        raise ToolError(violation.code, violation.message, violation.field)

    if plan_id:
        already = (
            ctx.gate.created_task_id(plan_id, int(item_index))
            if item_index is not None and ctx.approval.plan_id == plan_id
            else None
        )
        if already is not None:
            return {
                "task_id": already,
                "duplicate": False,
                "idempotent": True,
                "plan_id": plan_id,
                "item_index": int(item_index),
            }
        try:
            draft = ctx.gate.verify(ctx.approval, plan_id, item_index)
        except GateError as exc:
            raise ToolError(exc.code, exc.message, exc.field)
        planned = draft.items[int(item_index)]
        expected_title = str(planned.get("title", "")).strip()
        if expected_title and expected_title != args["title"].strip():
            raise ToolError(
                "E_PLAN_MISMATCH",
                "这条待办与已确认计划中的对应条目不一致，我不能擅自改写",
                "title",
            )
        if not due_date and planned.get("due_date"):
            due_date = str(planned["due_date"])
            offset = now.strftime("%z") or "+0800"
            due_at = f"{due_date}T23:59:00{offset[:3]}:{offset[3:]}"
        try:
            result = create_task_row(
                ctx.db,
                title=args["title"],
                course=args.get("course") or planned.get("course"),
                due_at=due_at,
                due_date=due_date,
                priority=priority,
                plan_id=plan_id,
                plan_hash=draft.plan_hash,
                item_index=int(item_index),
                confirm_source=ctx.approval.source,
                confirmed_at=draft.approved_at.isoformat(timespec="seconds")
                if draft.approved_at
                else None,
            )
        except Exception as exc:
            ctx.gate.mark_failed(plan_id, int(item_index), "E_DB")
            raise ToolError("E_DB", f"写库失败：{exc.__class__.__name__}")

        if result["duplicate"]:
            ctx.gate.mark_created(plan_id, int(item_index), int(result["existing_id"]))
        else:
            ctx.gate.mark_created(plan_id, int(item_index), int(result["task_id"]))
            ctx.turn_created.append(int(result["task_id"]))
        ctx.gate.finish(plan_id)
        from observability.logger import log_event

        log_event(
            "task_created",
            task_id=result.get("task_id"),
            plan_id=plan_id,
            item_index=int(item_index),
            duplicate=bool(result["duplicate"]),
        )
        return {
            "task_id": result.get("task_id"),
            "existing_id": result.get("existing_id"),
            "duplicate": bool(result["duplicate"]),
            "plan_id": plan_id,
            "item_index": int(item_index),
            "gate_state": ctx.gate.state(plan_id).value if ctx.gate.state(plan_id) else None,
        }

    result = create_task_row(
        ctx.db,
        title=args["title"],
        course=args.get("course"),
        due_at=due_at,
        due_date=due_date,
        priority=priority,
        confirm_source=ctx.approval.source if ctx.approval else "user_text",
        source="agent",
    )
    if not result["duplicate"]:
        ctx.turn_created.append(int(result["task_id"]))
    from observability.logger import log_event

    log_event(
        "task_created",
        task_id=result.get("task_id"),
        plan_id=None,
        duplicate=bool(result["duplicate"]),
    )
    return {
        "task_id": result.get("task_id"),
        "existing_id": result.get("existing_id"),
        "duplicate": bool(result["duplicate"]),
        "plan_id": None,
    }


SPEC = ToolSpec(
    name="create_task",
    description=(
        "把一条待办写入数据库（唯一会写数据的工具）。"
        "调用前必须已经获得用户的明确确认；按计划逐条创建时传入 plan_id 与 item_index。"
        "同一个计划条目重复调用是安全的，会返回第一次创建的任务 ID。"
    ),
    parameters=SCHEMA,
    handler=handle,
    write=True,
)
