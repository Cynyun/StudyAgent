"""M630 最小权限与写入策略：工具白名单、危险参数拦截。

本模块不依赖业务层，只返回结构化的 PolicyError，由工具层转成 ToolError。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

ALLOWED_TOOLS = frozenset(
    {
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
)
WRITE_TOOLS = frozenset(
    {
        "create_assignment",
        "update_assignment",
        "delete_assignment",
        "create_task",
        "update_task",
        "delete_task",
    }
)

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


@dataclass(frozen=True)
class PolicyError:
    code: str
    message: str
    field: str | None = None


class Policy:
    def __init__(self, allow_write: bool = True, max_title: int = 80) -> None:
        self.allow_write = allow_write
        self.max_title = max_title

    def check_tool(self, name: str) -> PolicyError | None:
        if name not in ALLOWED_TOOLS:
            return PolicyError("E_FORBIDDEN", "这个操作我不被允许执行")
        if name in WRITE_TOOLS and not self.allow_write:
            return PolicyError("E_FORBIDDEN", "写操作已被策略关闭")
        return None

    def check_write(
        self,
        title: str,
        course: str | None,
        due_at: datetime | None,
        now: datetime,
    ) -> PolicyError | None:
        clean = (title or "").strip()
        if not clean:
            return PolicyError("E_VALIDATION", "任务标题不能为空", "title")
        if len(clean) > self.max_title:
            return PolicyError(
                "E_VALIDATION", f"任务标题不能超过 {self.max_title} 个字", "title"
            )
        if _CONTROL.search(clean):
            return PolicyError("E_VALIDATION", "任务标题含有非法控制字符", "title")
        if course is not None and len(course) > 40:
            return PolicyError("E_VALIDATION", "课程名不能超过 40 个字", "course")
        if due_at is not None and due_at <= now:
            return PolicyError(
                "E_VALIDATION", "截止时间必须晚于当前时间，过去的日期不能建待办", "due_at"
            )
        return None
