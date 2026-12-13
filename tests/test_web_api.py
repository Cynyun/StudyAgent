"""M862 Web API 契约测试：封套、工具事件、计划、确认、错误码与静态资源。"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import load_config
from app.web.server import create_app


def _task_count(db_path: Path) -> int:
    with sqlite3.connect(str(db_path)) as conn:
        return int(conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0])


@pytest.fixture
def web(tmp_path):
    config = load_config(offline=True)
    config.db_path = tmp_path / "web.db"
    config.log_path = tmp_path / "run.jsonl"
    app = create_app(config, db_path=config.db_path)
    with TestClient(app) as client:
        response = client.post("/api/sessions")
        assert response.status_code == 201
        session_id = response.json()["data"]["session_id"]
        yield client, session_id, config, app


def _headers(session_id: str) -> dict[str, str]:
    return {"X-Session-Id": session_id}


class _ModelClient:
    name = "model-a"

    def list_models(self):
        return [{"id": "model-a"}, {"id": "model-b"}]

    def chat(self, messages, tools=None):  # pragma: no cover - 本测试不跑对话
        raise AssertionError("本测试不应调用 chat")


def test_model_list_and_switch(tmp_path):
    config = load_config(offline=True)
    config.offline = False
    config.db_path = tmp_path / "model-web.db"
    config.log_path = tmp_path / "run.jsonl"
    app = create_app(config, db_path=config.db_path, client=_ModelClient())
    with TestClient(app) as client:
        created = client.post("/api/sessions")
        assert created.status_code == 201
        session_id = created.json()["data"]["session_id"]
        assert created.json()["data"]["model"] == "model-a"

        listed = client.get("/api/models")
        assert listed.status_code == 200
        data = listed.json()["data"]
        assert data["available"] is True
        assert [item["id"] for item in data["models"]] == ["model-a", "model-b"]

        switched = client.post(
            f"/api/sessions/{session_id}/model",
            json={"model": "model-b"},
            headers=_headers(session_id),
        )
        assert switched.status_code == 200, switched.text
        assert switched.json()["data"]["model"] == "model-b"
        session = client.get(
            f"/api/sessions/{session_id}", headers=_headers(session_id)
        ).json()["data"]
        assert session["model"] == "model-b"

        rejected = client.post(
            f"/api/sessions/{session_id}/model",
            json={"model": "not-in-list"},
            headers=_headers(session_id),
        )
        assert rejected.status_code == 502
        assert rejected.json()["error"]["code"] == "E_MODEL"


def _make_plan(client, session_id):
    response = client.post(
        f"/api/sessions/{session_id}/messages",
        json={"text": "每天 2 小时帮我排学习计划"},
        headers=_headers(session_id),
    )
    assert response.status_code == 200, response.text
    turn = response.json()["data"]
    plan = turn["plan"]
    assert plan is not None
    return turn, plan


def test_health_and_tools_have_no_secrets(web):
    client, session_id, config, _ = web
    health = client.get("/api/health")
    assert health.status_code == 200
    data = health.json()["data"]
    assert data["status"] == "ok"
    assert data["tools"] == 10
    assert data["db"] == "ok"
    assert "api_key" not in str(data).lower()
    assert "base_url" not in str(data).lower()

    tools = client.get("/api/tools").json()["data"]
    assert tools["count"] == 10
    names = {tool["name"] for tool in tools["tools"]}
    assert names == {
        "get_assignments",
        "create_assignment",
        "update_assignment",
        "delete_assignment",
        "get_tasks",
        "create_task",
        "update_task",
        "delete_task",
        "draft_study_plan",
        "search_materials",
    }
    create = next(t for t in tools["tools"] if t["name"] == "create_task")
    assert create["write"] is True
    assert create["title"] == "创建待办"
    assert "先列出" in create["prompt"]
    assert all(tool.get("prompt") for tool in tools["tools"])


def test_pending_task_update_and_exact_delete_phrase(web):
    client, session_id, config, _ = web
    response = client.post(
        f"/api/sessions/{session_id}/messages",
        json={"text": "把任务 #1 的优先级改成高"},
        headers=_headers(session_id),
    )
    assert response.status_code == 200, response.text
    view = client.get(f"/api/sessions/{session_id}", headers=_headers(session_id)).json()["data"]
    assert view["pending_change"]["tool"] == "update_task"
    assert view["pending_change"]["requires_phrase"] is False

    response = client.post(
        f"/api/sessions/{session_id}/messages",
        json={"text": "确认"},
        headers=_headers(session_id),
    )
    assert response.status_code == 200
    with sqlite3.connect(str(config.db_path)) as conn:
        assert conn.execute("SELECT priority FROM tasks WHERE id=1").fetchone()[0] == "high"

    response = client.post(
        f"/api/sessions/{session_id}/messages",
        json={"text": "删除任务 #2"},
        headers=_headers(session_id),
    )
    assert response.status_code == 200
    view = client.get(f"/api/sessions/{session_id}", headers=_headers(session_id)).json()["data"]
    assert view["pending_change"]["requires_phrase"] is True

    # 普通确认不能删除
    client.post(
        f"/api/sessions/{session_id}/messages",
        json={"text": "确认"},
        headers=_headers(session_id),
    )
    with sqlite3.connect(str(config.db_path)) as conn:
        assert conn.execute("SELECT archived_at FROM tasks WHERE id=2").fetchone()[0] is None

    client.post(
        f"/api/sessions/{session_id}/messages",
        json={"text": "确认删除"},
        headers=_headers(session_id),
    )
    with sqlite3.connect(str(config.db_path)) as conn:
        assert conn.execute("SELECT archived_at FROM tasks WHERE id=2").fetchone()[0]


def test_overview_endpoints_are_read_only(web):
    client, _, config, _ = web
    before = _task_count(config.db_path)
    open_tasks = client.get("/api/overview/tasks?status=open")
    assert open_tasks.status_code == 200
    data = open_tasks.json()["data"]
    assert data["count"] == 3
    assert all(row["status"] in ("todo", "doing") for row in data["items"])

    done = client.get("/api/overview/tasks?status=done").json()["data"]
    assert done["count"] == 1
    assignments = client.get("/api/overview/assignments").json()["data"]
    assert assignments["count"] == 5
    assert _task_count(config.db_path) == before

    bad = client.get("/api/overview/tasks?status=deleted")
    assert bad.status_code == 400


def test_query_assignments_does_not_write(web):
    client, session_id, config, _ = web
    before = _task_count(config.db_path)
    response = client.post(
        f"/api/sessions/{session_id}/messages",
        json={"text": "我下周有哪些作业"},
        headers=_headers(session_id),
    )
    assert response.status_code == 200
    turn = response.json()["data"]
    assert turn["reply"]
    tools = [event["tool"] for event in turn["tool_events"] if event["phase"] == "end"]
    assert "get_assignments" in tools
    assert any(event["ok"] for event in turn["tool_events"] if event["phase"] == "end")
    assert _task_count(config.db_path) == before


def test_draft_plan_is_pending_and_not_written(web):
    client, session_id, config, _ = web
    before = _task_count(config.db_path)
    turn, plan = _make_plan(client, session_id)
    assert plan["state"] == "PENDING"
    assert plan["items"]
    assert plan["plan_id"].startswith("plan-")
    assert _task_count(config.db_path) == before


def test_confirm_creates_tasks_and_audits_ui(web):
    client, session_id, config, app = web
    _, plan = _make_plan(client, session_id)
    response = client.post(
        f"/api/sessions/{session_id}/plans/{plan['plan_id']}/confirm",
        json={"plan_hash": plan["plan_hash"]},
        headers=_headers(session_id),
    )
    assert response.status_code == 200, response.text
    turn = response.json()["data"]
    assert turn["decision"] == "CONFIRM"
    assert turn["plan"]["state"] == "CONSUMED"
    assert len(turn["created_tasks"]) == len(plan["items"])
    assert all(task["task_id"] for task in turn["created_tasks"])

    with sqlite3.connect(str(config.db_path)) as conn:
        sources = {
            row[0]
            for row in conn.execute(
                "SELECT confirm_source FROM write_audit WHERE plan_id = ?", (plan["plan_id"],)
            )
        }
    assert sources == {"ui"}

    with sqlite3.connect(str(config.db_path)) as conn:
        managed = conn.execute("SELECT plan_id FROM tasks WHERE plan_id = ?", (plan["plan_id"],)).fetchall()
    assert len(managed) == len(plan["items"])

    view = client.get(f"/api/sessions/{session_id}", headers=_headers(session_id)).json()["data"]
    cards = [
        message
        for message in view["messages"]
        if message.get("plan") and message["plan"]["plan_id"] == plan["plan_id"]
    ]
    assert len(cards) == 1
    assert cards[0]["plan"]["state"] == "CONSUMED"

    # 重复确认不重复写入
    again = client.post(
        f"/api/sessions/{session_id}/plans/{plan['plan_id']}/confirm",
        json={},
        headers=_headers(session_id),
    )
    assert again.status_code == 409
    assert again.json()["error"]["code"] in {"E_NOT_APPROVED", "E_PLAN_MISMATCH"}


def test_confirm_unknown_plan_returns_404(web):
    client, session_id, config, _ = web
    before = _task_count(config.db_path)
    response = client.post(
        f"/api/sessions/{session_id}/plans/plan-doesnotexist/confirm",
        json={},
        headers=_headers(session_id),
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "E_PLAN_NOT_FOUND"
    assert _task_count(config.db_path) == before


def test_ambiguous_reply_does_not_confirm(web):
    client, session_id, config, app = web
    _, plan = _make_plan(client, session_id)
    before = _task_count(config.db_path)
    response = client.post(
        f"/api/sessions/{session_id}/messages",
        json={"text": "好的，按你的来"},
        headers=_headers(session_id),
    )
    assert response.status_code == 200
    turn = response.json()["data"]
    assert turn["decision"] == "AMBIGUOUS"
    assert _task_count(config.db_path) == before
    session = app.state.manager.get(session_id)
    assert session.loop.gate.get(plan["plan_id"]).state.value == "PENDING"


def test_typed_confirmation_updates_same_plan_card(web):
    client, session_id, config, _ = web
    _, plan = _make_plan(client, session_id)
    response = client.post(
        f"/api/sessions/{session_id}/messages",
        json={"text": "确认"},
        headers=_headers(session_id),
    )
    assert response.status_code == 200
    turn = response.json()["data"]
    assert turn["decision"] == "CONFIRM"
    assert turn["plan"]["plan_id"] == plan["plan_id"]
    assert turn["plan"]["state"] == "CONSUMED"
    assert turn["created_tasks"]

    view = client.get(f"/api/sessions/{session_id}", headers=_headers(session_id)).json()["data"]
    with_plan = [m for m in view["messages"] if m.get("plan") and m["plan"]["plan_id"] == plan["plan_id"]]
    assert len(with_plan) == 1
    assert with_plan[0]["plan"]["state"] == "CONSUMED"
    assert view["messages"][-1]["plan"] is None


def test_reject_plan(web):
    client, session_id, config, app = web
    _, plan = _make_plan(client, session_id)
    before = _task_count(config.db_path)
    response = client.post(
        f"/api/sessions/{session_id}/plans/{plan['plan_id']}/reject",
        json={"reason": "先不创建"},
        headers=_headers(session_id),
    )
    assert response.status_code == 200
    assert response.json()["data"]["state"] == "REJECTED"
    assert _task_count(config.db_path) == before


def test_reset_archives_old_session_and_starts_new(web):
    client, session_id, config, app = web
    _, plan = _make_plan(client, session_id)
    before = _task_count(config.db_path)
    response = client.post(f"/api/sessions/{session_id}/reset", headers=_headers(session_id))
    assert response.status_code == 200
    fresh = response.json()["data"]
    new_session_id = fresh["session_id"]
    assert new_session_id != session_id
    assert fresh["messages"] == []
    assert fresh["pending_plan"] is None
    assert _task_count(config.db_path) == before

    new_view = client.get(
        f"/api/sessions/{new_session_id}", headers=_headers(new_session_id)
    ).json()["data"]
    assert new_view["messages"] == []
    assert new_view["pending_plan"] is None

    # 旧会话已从内存移除；历史里保留只读快照，且待确认计划被标记为取消。
    assert client.get(f"/api/sessions/{session_id}", headers=_headers(session_id)).status_code == 404
    history = client.get(f"/api/history/sessions/{session_id}")
    assert history.status_code == 200
    detail = history.json()["data"]
    assert detail["messages"]
    snapshots = [m["plan"] for m in detail["messages"] if m.get("plan")]
    assert snapshots and snapshots[0]["plan_id"] == plan["plan_id"]
    assert snapshots[0]["state"] == "REJECTED"


def test_history_api_persists_messages_and_plan(web):
    client, session_id, config, _ = web
    _, plan = _make_plan(client, session_id)
    before = _task_count(config.db_path)

    response = client.get("/api/history")
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["stats"]["assignments"] >= 1
    assert data["stats"]["open_tasks"] >= 1
    assert data["recent_tasks"]
    row = next(item for item in data["sessions"] if item["session_id"] == session_id)
    assert row["message_count"] == 2
    assert row["created_tasks"] == 0
    assert row["preview"] == "每天 2 小时帮我排学习计划"

    detail = client.get(f"/api/history/sessions/{session_id}")
    assert detail.status_code == 200
    payload = detail.json()["data"]
    assert payload["messages"]
    assert any((m.get("plan") or {}).get("plan_id") == plan["plan_id"] for m in payload["messages"])

    # 历史接口只读：读取不会创建待办，也不要求 X-Session-Id。
    assert _task_count(config.db_path) == before
    assert client.get("/api/history/sessions/does-not-exist").status_code == 404


def test_history_survives_app_restart(tmp_path):
    config = load_config(offline=True)
    config.db_path = tmp_path / "restart.db"
    config.log_path = tmp_path / "run.jsonl"

    first = create_app(config, db_path=config.db_path)
    with TestClient(first) as client:
        session_id = client.post("/api/sessions").json()["data"]["session_id"]
        response = client.post(
            f"/api/sessions/{session_id}/messages",
            json={"text": "每天 2 小时帮我排学习计划"},
            headers=_headers(session_id),
        )
        assert response.status_code == 200

    second = create_app(config, db_path=config.db_path)
    with TestClient(second) as client:
        history = client.get("/api/history").json()["data"]
        assert any(item["session_id"] == session_id for item in history["sessions"])
        detail = client.get(f"/api/history/sessions/{session_id}").json()["data"]
        assert detail["messages"]
        assert any(message.get("plan") for message in detail["messages"])


def test_session_header_is_required(web):
    client, session_id, _, _ = web
    assert client.get(f"/api/sessions/{session_id}").status_code == 404
    assert (
        client.get(f"/api/sessions/{session_id}", headers={"X-Session-Id": "other"}).status_code
        == 404
    )


def test_static_page_headers_and_traversal(web):
    client, _, _, _ = web
    index = client.get("/")
    assert index.status_code == 200
    assert "StudyAgent" in index.text
    assert "default-src 'self'" in index.headers["content-security-policy"]
    assert index.headers["x-frame-options"] == "DENY"
    assert index.headers["x-content-type-options"] == "nosniff"

    assert client.get("/static/%2e%2e/.env").status_code == 404
    assert client.get("/static/..%2f.env").status_code == 404


def test_expired_plan_is_rejected(tmp_path):
    config = load_config(offline=True)
    config.db_path = tmp_path / "expired.db"
    config.log_path = tmp_path / "run.jsonl"
    config.confirm_ttl_seconds = 1
    app = create_app(config, db_path=config.db_path)
    with TestClient(app) as client:
        session_id = client.post("/api/sessions").json()["data"]["session_id"]
        _, plan = _make_plan(client, session_id)
        before = _task_count(config.db_path)
        time.sleep(1.15)
        response = client.post(
            f"/api/sessions/{session_id}/plans/{plan['plan_id']}/confirm",
            json={},
            headers=_headers(session_id),
        )
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "E_EXPIRED"
        assert _task_count(config.db_path) == before


def test_validation_errors_use_envelope(web):
    client, session_id, _, _ = web
    empty = client.post(
        f"/api/sessions/{session_id}/messages", json={"text": "  "}, headers=_headers(session_id)
    )
    assert empty.status_code == 400
    assert empty.json()["ok"] is False
    assert empty.json()["error"]["code"] == "E_VALIDATION"

    too_long = client.post(
        f"/api/sessions/{session_id}/messages",
        json={"text": "x" * 2500},
        headers=_headers(session_id),
    )
    assert too_long.status_code == 400
    assert too_long.json()["error"]["code"] == "E_VALIDATION"


def test_static_assets_revalidate(web):
    """HTML/JS/CSS 不能长期命中 memory cache，否则 app.js 与 api.js 会版本错配。"""
    client, _, _, _ = web
    for path in ("/", "/static/js/app.js", "/static/js/api.js", "/static/css/app.css"):
        response = client.get(path)
        assert response.status_code == 200, path
        assert "no-cache" in response.headers.get("cache-control", ""), path
