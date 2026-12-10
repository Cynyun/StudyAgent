"""M240 上下文：运行期通知不得以 system 角色插入对话中部。"""
from __future__ import annotations

from agent.context import Conversation


def _conv() -> Conversation:
    return Conversation(system_prompt="你是学习助理")


def test_runtime_notice_uses_user_role() -> None:
    conv = _conv()
    conv.add_user("帮我看看作业")
    conv.add_system("系统通知：用户刚刚明确确认了计划 plan-x（2 条）。")

    roles = [m["role"] for m in conv.messages]
    assert roles == ["system", "user", "user"]
    assert conv.messages[-1]["content"].startswith("系统通知：")
    # 只有第一段 system，满足 llama.cpp 等严格模板
    assert sum(1 for m in conv.messages if m["role"] == "system") == 1


def test_clear_notices_removes_only_notices() -> None:
    conv = _conv()
    conv.add_user("生成计划")
    conv.add_assistant("这是计划")
    conv.add_system("系统通知：用户拒绝了计划 plan-x。")
    conv.add_user("确认")

    conv.clear_notices()

    assert [m["content"] for m in conv.messages] == [
        "你是学习助理",
        "生成计划",
        "这是计划",
        "确认",
    ]
