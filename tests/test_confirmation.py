from datetime import datetime, timedelta, timezone

import pytest

from safety.confirmation import (
    AMBIGUOUS,
    CONFIRM,
    MODIFY,
    NONE,
    REJECT,
    ConfirmGate,
    GateError,
    classify,
)

ITEMS = [
    {"index": 0, "title": "习题册 3.1", "course": "高等数学", "due_date": "2026-12-07", "day": "2026-12-04", "est_minutes": 60, "priority": "high", "source": "db"},
    {"index": 1, "title": "Unit 5 Essay", "course": "大学英语", "due_date": "2026-12-09", "day": "2026-12-05", "est_minutes": 60, "priority": "low", "source": "db"},
]


def test_approve_then_verify():
    gate = ConfirmGate()
    draft = gate.propose(ITEMS, 120, 7)
    with pytest.raises(GateError) as excinfo:
        gate.verify(None, draft.plan_id, 0)
    assert excinfo.value.code == "E_NOT_APPROVED"

    handle = gate.approve(draft.plan_id, source="user_text", evidence="确认")
    verified = gate.verify(handle, draft.plan_id, 1)
    assert verified.plan_id == draft.plan_id
    assert verified.state.value == "APPROVED"


def test_plan_hash_mismatch():
    gate = ConfirmGate()
    draft = gate.propose(ITEMS, 120, 7)
    handle = gate.approve(draft.plan_id, source="user_text")
    other = gate.propose(ITEMS[:1], 60, 7)
    with pytest.raises(GateError) as excinfo:
        gate.verify(handle, other.plan_id, 0)
    assert excinfo.value.code == "E_PLAN_MISMATCH"


def test_expired_after_ttl():
    clock = {"now": datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc)}
    gate = ConfirmGate(ttl_seconds=60, now=lambda: clock["now"])
    draft = gate.propose(ITEMS, 120, 7)
    clock["now"] = clock["now"] + timedelta(seconds=61)
    with pytest.raises(GateError) as excinfo:
        gate.approve(draft.plan_id, source="user_text")
    assert excinfo.value.code == "E_EXPIRED"


def test_finish_consumed_and_partial():
    gate = ConfirmGate()
    draft = gate.propose(ITEMS, 120, 7)
    gate.approve(draft.plan_id, source="user_text")
    gate.mark_created(draft.plan_id, 0, 101)
    gate.mark_created(draft.plan_id, 1, 102)
    assert gate.finish(draft.plan_id).value == "CONSUMED"

    second = gate.propose(ITEMS, 120, 7)
    gate.approve(second.plan_id, source="user_text")
    gate.mark_created(second.plan_id, 0, 103)
    gate.mark_failed(second.plan_id, 1, "E_DB")
    assert gate.finish(second.plan_id).value == "PARTIAL"
    assert len(gate.remaining(second.plan_id)) == 1


def test_reject_and_supersede():
    gate = ConfirmGate()
    draft = gate.propose(ITEMS, 120, 7)
    gate.reject(draft.plan_id, "不要")
    assert gate.state(draft.plan_id).value == "REJECTED"
    with pytest.raises(GateError):
        gate.approve(draft.plan_id, source="user_text")


def test_classify_rules():
    assert classify("确认") == CONFIRM
    assert classify("就这样吧") == CONFIRM
    assert classify("好的，按你的来") == AMBIGUOUS
    assert classify("先别创建") == REJECT
    assert classify("把第二条改成周五") == MODIFY
    assert classify("今天天气不错") == NONE
