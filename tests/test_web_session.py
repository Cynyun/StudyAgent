"""M863 Web 会话/锁/确认绑定：每个标签页独立 loop、确认对象不漂移、并发拒绝。"""
from __future__ import annotations

import sqlite3
import threading
import time

import pytest

from app.config import load_config
from app.web.schemas import AppError
from app.web.session import WebSessionManager
from eval.fake_llm import OfflinePlanner


def _task_count(db_path) -> int:
    with sqlite3.connect(str(db_path)) as conn:
        return int(conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0])


def _make_manager(tmp_path, client=None) -> WebSessionManager:
    config = load_config(offline=True)
    config.db_path = tmp_path / "session.db"
    config.log_path = tmp_path / "run.jsonl"
    return WebSessionManager(config, db_path=config.db_path, client=client)


def _plan(session):
    session.run_message("每天 2 小时帮我排学习计划")
    plan_id = session.loop.last_plan_id
    assert plan_id
    return plan_id, session.session_view()["messages"][-1]["plan"]


def test_sessions_are_isolated(tmp_path):
    manager = _make_manager(tmp_path)
    first = manager.create()
    second = manager.create()
    try:
        plan_id, plan = _plan(first)
        assert plan["state"] == "PENDING"
        assert second.loop.gate.get(plan_id) is None
        with pytest.raises(AppError) as excinfo:
            second.confirm(plan_id)
        assert excinfo.value.code == "E_PLAN_NOT_FOUND"
    finally:
        manager.close_all()


def test_confirm_binds_exact_plan_id(tmp_path):
    manager = _make_manager(tmp_path)
    session = manager.create()
    try:
        first_id, _ = _plan(session)
        session.run_message("再帮我排一份计划")
        second_id = session.loop.last_plan_id
        assert second_id and second_id != first_id

        turn = session.confirm(first_id)
        assert turn["plan"]["state"] == "CONSUMED"
        assert session.loop.gate.get(second_id).state.value == "PENDING"
        # 确认第一份计划不会消费第二份；第二份仍可单独拒绝
        rejected = session.reject_plan(second_id)
        assert rejected["state"] == "REJECTED"
    finally:
        manager.close_all()


def test_confirm_hash_mismatch_writes_nothing(tmp_path):
    manager = _make_manager(tmp_path)
    session = manager.create()
    try:
        before = _task_count(manager.config.db_path)
        plan_id, _ = _plan(session)
        with pytest.raises(AppError) as excinfo:
            session.confirm(plan_id, plan_hash="deadbeef")
        assert excinfo.value.code == "E_PLAN_MISMATCH"
        assert session.loop.gate.get(plan_id).state.value == "PENDING"
        assert _task_count(manager.config.db_path) == before
    finally:
        manager.close_all()


class _SlowPlanner:
    name = "slow-offline"

    def __init__(self) -> None:
        self.inner = OfflinePlanner()

    def chat(self, messages, tools=None):
        time.sleep(0.35)
        return self.inner.chat(messages, tools)


def test_second_turn_gets_busy(tmp_path):
    manager = _make_manager(tmp_path, client=_SlowPlanner())
    session = manager.create()
    results: list[object] = []
    barrier = threading.Barrier(2)

    def worker():
        barrier.wait()
        try:
            results.append(session.run_message("我下周有哪些作业"))
        except AppError as exc:
            results.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    try:
        errors = [item for item in results if isinstance(item, AppError)]
        successes = [item for item in results if isinstance(item, dict)]
        assert len(successes) == 1
        assert len(errors) == 1
        assert errors[0].code == "E_BUSY"
    finally:
        manager.close_all()


def test_reset_rejects_pending_and_clears_messages(tmp_path):
    manager = _make_manager(tmp_path)
    session = manager.create()
    try:
        before = _task_count(manager.config.db_path)
        plan_id, _ = _plan(session)
        session.reset()
        assert session.transcript == []
        assert session.loop.gate.get(plan_id).state.value == "REJECTED"
        assert session.session_view()["pending_plan"] is None
        assert _task_count(manager.config.db_path) == before
    finally:
        manager.close_all()


def test_snapshot_reflects_expiry(tmp_path):
    manager = _make_manager(tmp_path)
    manager.config.confirm_ttl_seconds = 1
    session = manager.create()
    try:
        plan_id, _ = _plan(session)
        time.sleep(1.15)
        view = session.session_view()
        assert view["pending_plan"] is None
        plan_snapshots = [m["plan"] for m in view["messages"] if m.get("plan")]
        assert plan_snapshots and plan_snapshots[0]["state"] == "EXPIRED"
    finally:
        manager.close_all()