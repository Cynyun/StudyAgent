from datetime import datetime, timedelta

from safety.confirmation import ApprovalHandle
from tools.models import ToolContext


def _ctx(db, gate, approval=None):
    now = datetime.now().astimezone()
    return ToolContext(
        db=db, gate=gate, approval=approval, today=now.date(), now=lambda: now
    )


def _approval():
    now = datetime.now().astimezone()
    return ApprovalHandle(
        plan_id="",
        plan_hash="",
        nonce="test",
        expires_at=now + timedelta(minutes=5),
        source="user_text",
    )


def test_task_update_and_delete_require_approval(db, gate, registry):
    ctx = _ctx(db, gate)
    before = db.query_one("SELECT * FROM tasks WHERE id=1")
    update = registry.dispatch("update_task", {"task_id": 1, "priority": "high"}, ctx)
    delete = registry.dispatch("delete_task", {"task_id": 1}, ctx)
    assert update["error"]["code"] == "E_NOT_APPROVED"
    assert delete["error"]["code"] == "E_NOT_APPROVED"
    assert db.query_one("SELECT priority, archived_at FROM tasks WHERE id=1") == {
        "priority": before["priority"],
        "archived_at": None,
    }


def test_update_task_changes_fields_and_writes_audit(db, gate, registry):
    ctx = _ctx(db, gate, _approval())
    envelope = registry.dispatch(
        "update_task",
        {"task_id": 1, "priority": "high", "status": "done", "title": "更新后的任务"},
        ctx,
    )
    assert envelope["ok"] is True, envelope
    data = envelope["data"]
    assert data["changed"] is True
    assert data["after"]["priority"] == "high"
    assert data["after"]["status"] == "done"
    assert data["after"]["title"] == "更新后的任务"
    row = db.query_one("SELECT * FROM change_audit WHERE entity_type='task' AND action='update'")
    assert row is not None
    assert '"priority": "high"' in row["after_json"]


def test_delete_task_is_soft_and_hides_from_queries(db, gate, registry):
    ctx = _ctx(db, gate, _approval())
    envelope = registry.dispatch("delete_task", {"task_id": 2}, ctx)
    assert envelope["ok"] is True, envelope
    assert db.query_one("SELECT archived_at FROM tasks WHERE id=2")["archived_at"]
    listed = registry.dispatch("get_tasks", {}, _ctx(db, gate))
    assert all(row["id"] != 2 for row in listed["data"]["tasks"])


def test_assignment_crud_soft_delete_and_duplicates(db, gate, registry):
    ctx = _ctx(db, gate, _approval())
    due = (datetime.now().astimezone() + timedelta(days=4)).date().isoformat()
    args = {
        "course": "测试课程",
        "title": "重复作业",
        "kind": "homework",
        "due_at": f"{due}T23:59:00+08:00",
        "est_minutes": 45,
    }
    first = registry.dispatch("create_assignment", args, ctx)
    second = registry.dispatch("create_assignment", args, ctx)
    assert first["ok"] is True, first
    assert second["ok"] is True, second
    assert first["data"]["assignment_id"] != second["data"]["assignment_id"]

    assignment_id = first["data"]["assignment_id"]
    updated = registry.dispatch(
        "update_assignment",
        {"assignment_id": assignment_id, "title": "改名后的作业", "est_minutes": 60},
        ctx,
    )
    assert updated["ok"] is True, updated
    assert updated["data"]["after"]["title"] == "改名后的作业"

    listed = registry.dispatch("get_assignments", {}, _ctx(db, gate))
    assert listed["data"]["count"] == 7  # 5 条种子 + 2 条重复

    deleted = registry.dispatch("delete_assignment", {"assignment_id": assignment_id}, ctx)
    assert deleted["ok"] is True, deleted
    assert db.query_one(
        "SELECT archived_at FROM assignments WHERE id=?", [assignment_id]
    )["archived_at"]
    listed = registry.dispatch("get_assignments", {}, _ctx(db, gate))
    assert all(row["id"] != assignment_id for row in listed["data"]["assignments"])


def test_assignment_write_requires_approval(db, gate, registry):
    due = (datetime.now().astimezone() + timedelta(days=4)).date().isoformat()
    envelope = registry.dispatch(
        "create_assignment",
        {"course": "无确认", "title": "不能写", "due_at": f"{due}T23:59:00+08:00"},
        _ctx(db, gate),
    )
    assert envelope["error"]["code"] == "E_NOT_APPROVED"


def test_change_audit_covers_assignment_delete(db, gate, registry):
    ctx = _ctx(db, gate, _approval())
    due = (datetime.now().astimezone() + timedelta(days=5)).date().isoformat()
    created = registry.dispatch(
        "create_assignment",
        {"course": "审计课", "title": "审计作业", "due_at": f"{due}T23:59:00+08:00"},
        ctx,
    )
    assignment_id = created["data"]["assignment_id"]
    registry.dispatch("delete_assignment", {"assignment_id": assignment_id}, ctx)
    rows = db.query(
        "SELECT action FROM change_audit WHERE entity_type='assignment' AND entity_id=? "
        "ORDER BY id",
        [assignment_id],
    )
    assert [row["action"] for row in rows] == ["create", "delete"]
