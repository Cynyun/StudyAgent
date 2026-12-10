from datetime import datetime, timedelta

import pytest

from safety.confirmation import ConfirmGate
from tools.models import ToolContext, ToolError, validate_args
from tools.plan import SPEC as PLAN_SPEC


def _ctx(db, gate, approval=None):
    now = datetime.now().astimezone()
    return ToolContext(db=db, gate=gate, approval=approval, today=now.date(), now=lambda: now)


def test_validate_args_rejects_missing_required():
    with pytest.raises(ToolError) as excinfo:
        validate_args({"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"]}, {})
    assert excinfo.value.code == "E_VALIDATION"


def test_validate_args_type_and_range():
    schema = {
        "type": "object",
        "properties": {"n": {"type": "integer", "minimum": 1, "maximum": 5}},
        "required": [],
    }
    with pytest.raises(ToolError):
        validate_args(schema, {"n": "3"})
    with pytest.raises(ToolError):
        validate_args(schema, {"n": 9})


def test_get_assignments_filters(db, gate, registry):
    ctx = _ctx(db, gate)
    envelope = registry.dispatch("get_assignments", {"course": "数学"}, ctx)
    assert envelope["ok"] is True
    assert envelope["data"]["count"] >= 1
    assert all("数学" in row["course"] for row in envelope["data"]["assignments"])
    assert envelope["meta"]["tool"] == "get_assignments"


def test_get_tasks_status_filter(db, gate, registry):
    ctx = _ctx(db, gate)
    envelope = registry.dispatch("get_tasks", {"status": "done"}, ctx)
    assert envelope["ok"] is True
    assert all(row["status"] == "done" for row in envelope["data"]["tasks"])


def test_unknown_tool_is_forbidden(db, gate, registry):
    envelope = registry.dispatch("drop_database", {}, _ctx(db, gate))
    assert envelope["ok"] is False
    assert envelope["error"]["code"] == "E_FORBIDDEN"


def test_write_requires_approval(db, gate, registry):
    ctx = _ctx(db, gate)
    before = db.table_count("tasks")
    envelope = registry.dispatch(
        "create_task", {"title": "线性代数复习", "due_at": (datetime.now().astimezone() + timedelta(days=2)).isoformat()}, ctx
    )
    assert envelope["ok"] is False
    assert envelope["error"]["code"] == "E_NOT_APPROVED"
    assert db.table_count("tasks") == before


def test_write_with_approval_creates_once(db, gate, registry):
    ctx = _ctx(db, gate)
    draft = gate.propose(
        [{"index": 0, "title": "概率论作业", "course": "概率论", "due_date": (datetime.now().date() + timedelta(days=3)).isoformat(), "day": "x", "est_minutes": 60, "priority": "high", "source": "db"}],
        120, 7,
    )
    ctx.approval = gate.approve(draft.plan_id, source="user_text")
    due = (datetime.now().astimezone() + timedelta(days=3)).date().isoformat()
    args = {"title": "概率论作业", "course": "概率论", "due_at": f"{due}T23:59:00+08:00", "plan_id": draft.plan_id, "item_index": 0}
    first = registry.dispatch("create_task", args, ctx)
    assert first["ok"] is True, first
    assert first["data"]["task_id"] > 0
    second = registry.dispatch("create_task", args, ctx)
    assert second["ok"] is True
    assert second["data"].get("idempotent") is True
    assert db.table_count("write_audit") == 1


def test_plan_tool_registers_in_gate(db, gate, registry):
    envelope = registry.dispatch("draft_study_plan", {"budget_min_per_day": 60}, _ctx(db, gate))
    assert envelope["ok"] is True
    data = envelope["data"]
    assert data["plan_id"].startswith("plan-")
    assert gate.state(data["plan_id"]).value == "PENDING"
    assert PLAN_SPEC.name == "draft_study_plan"
