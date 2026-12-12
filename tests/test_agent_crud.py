from agent.llm_client import LLMReply, ModelError, ToolCall
from agent.loop import AgentLoop


class ScriptedClient:
    name = "scripted"

    def __init__(self, replies):
        self.replies = list(replies)

    def chat(self, messages, tools=None):
        if not self.replies:
            return LLMReply(content="完成。")
        return self.replies.pop(0)


def _loop(db, gate, registry, replies):
    return AgentLoop(registry, ScriptedClient(replies), db, gate)


def test_delete_requires_exact_phrase_and_replays_once(db, gate, registry):
    loop = _loop(
        db,
        gate,
        registry,
        [
            LLMReply(
                content="",
                tool_calls=[ToolCall(id="c1", name="delete_task", args={"task_id": 1})],
            ),
            LLMReply(content="删除任务 #1 需要你确认。"),
            LLMReply(content="请回复确认删除。"),
            LLMReply(content="已删除任务 #1。"),
        ],
    )
    first = loop.run_turn("删除任务 #1")
    assert "确认" in first
    pending = loop.pending_change_view()
    assert pending is not None
    assert pending["requires_phrase"] is True
    assert db.query_one("SELECT archived_at FROM tasks WHERE id=1")["archived_at"] is None

    # 普通“确认”不构成删除确认
    loop.run_turn("确认")
    assert loop.pending_change_view() is not None
    assert db.query_one("SELECT archived_at FROM tasks WHERE id=1")["archived_at"] is None

    loop.run_turn("确认删除")
    assert loop.pending_change_view() is None
    assert db.query_one("SELECT archived_at FROM tasks WHERE id=1")["archived_at"]
    assert db.query_one(
        "SELECT action FROM change_audit WHERE entity_type='task' AND entity_id=1 "
        "ORDER BY id DESC LIMIT 1"
    )["action"] == "delete"


def test_batch_pending_collects_all_writes_and_executes_in_order(db, gate, registry):
    loop = _loop(
        db,
        gate,
        registry,
        [
            LLMReply(
                content="",
                tool_calls=[
                    ToolCall(id="c1", name="update_task", args={"task_id": 4, "priority": "high"}),
                    ToolCall(id="c2", name="delete_task", args={"task_id": 2}),
                ],
            ),
            LLMReply(content="请确认这两项变更。"),
            LLMReply(content="两项都已执行。"),
        ],
    )
    loop.run_turn("把任务 1 优先级改成高，并删除任务 2")
    pending = loop.pending_change_view()
    assert pending is not None
    assert pending["count"] == 2
    assert [a["tool"] for a in pending["actions"]] == ["update_task", "delete_task"]
    assert pending["requires_phrase"] is True  # 批次含删除，必须“确认删除”
    assert db.query_one("SELECT priority FROM tasks WHERE id=4")["priority"] != "high"
    assert db.query_one("SELECT archived_at FROM tasks WHERE id=2")["archived_at"] is None

    loop.run_turn("确认删除")
    assert loop.pending_change_view() is None
    assert db.query_one("SELECT priority FROM tasks WHERE id=4")["priority"] == "high"
    assert db.query_one("SELECT archived_at FROM tasks WHERE id=2")["archived_at"]

    # 回放必须先生成 assistant.tool_calls，再追加 tool 结果，不能出现孤立 tool 消息
    messages = loop.conv.messages
    current_ids: set[str] = set()
    for message in messages:
        if message.get("role") == "assistant" and message.get("tool_calls"):
            current_ids = {call["id"] for call in message["tool_calls"]}
        if message.get("role") == "tool":
            assert message["tool_call_id"] in current_ids


def test_batch_replay_model_failure_still_reports_real_result(db, gate, registry):
    class FailingClient:
        name = "failing"

        def __init__(self, replies):
            self.replies = list(replies)

        def chat(self, messages, tools=None):
            if self.replies:
                return self.replies.pop(0)
            raise ModelError("model down")

    loop = AgentLoop(
        registry,
        FailingClient(
            [
                LLMReply(
                    content="",
                    tool_calls=[
                        ToolCall(id="c1", name="update_task", args={"task_id": 1, "priority": "high"}),
                        ToolCall(id="c2", name="update_task", args={"task_id": 3, "status": "done"}),
                    ],
                ),
                LLMReply(content="请确认这两项修改。"),
            ]
        ),
        db,
        gate,
    )
    loop.run_turn("把任务 1 改为高优先级，把任务 3 标记完成")
    reply = loop.run_turn("确认")
    assert "已按确认顺序执行 2 项" in reply
    assert "没有执行任何操作" not in reply
    assert db.query_one("SELECT priority FROM tasks WHERE id=1")["priority"] == "high"
    assert db.query_one("SELECT status FROM tasks WHERE id=3")["status"] == "done"


def test_update_confirmation_writes_once_and_audits(db, gate, registry):
    loop = _loop(
        db,
        gate,
        registry,
        [
            LLMReply(
                content="",
                tool_calls=[
                    ToolCall(
                        id="c1",
                        name="update_task",
                        args={"task_id": 1, "priority": "high", "status": "done"},
                    )
                ],
            ),
            LLMReply(content="已更新任务 #1。"),
            LLMReply(content="任务 #1 已更新。"),
        ],
    )
    loop.run_turn("把任务 1 标记完成并设为高优先级")
    assert loop.pending_change_view()["tool"] == "update_task"
    loop.run_turn("确认")
    assert loop.pending_change_view() is None
    row = db.query_one("SELECT priority, status FROM tasks WHERE id=1")
    assert row == {"priority": "high", "status": "done"}
    count = db.scalar(
        "SELECT COUNT(*) FROM change_audit WHERE entity_type='task' AND entity_id=1 "
        "AND action='update'"
    )
    assert count == 1
