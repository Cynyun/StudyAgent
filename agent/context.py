"""M240 上下文：多轮消息、槽位继承（课程/日期）、窗口裁剪。"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from agent.timeparse import parse_range

MAX_MESSAGES = 40
NOTICE_PREFIX = "系统通知："


def _is_notice(message: dict[str, Any]) -> bool:
    return (
        message.get("role") in {"system", "user"}
        and str(message.get("content", "")).startswith(NOTICE_PREFIX)
    )


@dataclass
class Conversation:
    system_prompt: str
    today: date = field(default_factory=date.today)
    messages: list[dict[str, Any]] = field(default_factory=list)
    last_course: str | None = None
    last_due_before: str | None = None
    courses: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.messages:
            self.messages.append({"role": "system", "content": self.system_prompt})

    # --- 槽位 -------------------------------------------------------
    def note_user_text(self, text: str) -> None:
        """从用户话里沿用课程与时间范围（F07 上下文保持）。"""
        body = text or ""
        for course in self.courses:
            if course and course in body:
                self.last_course = course
                break
        span = parse_range(body, self.today)
        if span is not None:
            self.last_due_before = span[1].isoformat()

    def slots(self) -> dict[str, Any]:
        return {"last_course": self.last_course, "last_due_before": self.last_due_before}

    # --- 消息 -------------------------------------------------------
    def add_user(self, text: str | list[dict[str, Any]]) -> None:
        self.messages.append({"role": "user", "content": text})

    def add_assistant(self, content: str, tool_calls: list[dict[str, Any]] | None = None) -> None:
        message: dict[str, Any] = {"role": "assistant", "content": content or ""}
        if tool_calls:
            message["tool_calls"] = tool_calls
        self.messages.append(message)

    def add_tool_result(self, tool_call_id: str, name: str, envelope: dict[str, Any]) -> None:
        self.messages.append(
            {
                "role": "tool",
                "tool_call_id": tool_call_id,
                "name": name,
                "content": json.dumps(envelope, ensure_ascii=False),
            }
        )

    def add_system(self, text: str) -> None:
        """运行期通知（确认结果等）。

        注意：role 用 "user" 而不是 "system"。多数本地推理服务（llama.cpp、
        vLLM 的严格模板）要求 system 只能出现在对话最前，中途插入 system
        会直接 500。通知统一以 "系统通知：" 前缀区分，clear_notices 依据该
        前缀清理，模型侧语义不变。
        """
        if not text.startswith(NOTICE_PREFIX):
            text = NOTICE_PREFIX + text
        self.messages.append({"role": "user", "content": text})

    def view(self) -> list[dict[str, Any]]:
        """裁剪：保留 system + 最近 MAX_MESSAGES 条，保证 tool 消息不孤立。"""
        if len(self.messages) <= MAX_MESSAGES:
            return list(self.messages)
        head = self.messages[0]
        tail = self.messages[-MAX_MESSAGES:]
        while tail and tail[0].get("role") == "tool":
            tail = tail[1:]
        return [head] + tail

    def clear_notices(self) -> None:
        """清掉上一轮的系统通知，避免确认状态跨轮残留。"""
        self.messages = [
            message
            for index, message in enumerate(self.messages)
            if index == 0 or not _is_notice(message)
        ]

    def reset_window(self) -> None:
        self.messages = self.messages[:1]
