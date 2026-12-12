"""M720 trace 上下文：trace_id / turn_id / step 与计时工具。

本模块只依赖标准库，供 logger 与所有业务模块使用；不得反向依赖业务层。
"""
from __future__ import annotations

import contextvars
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Iterator


@dataclass
class TraceContext:
    """一次会话（trace）内的编排上下文。"""

    trace_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    turn_id: str | None = None
    step: int = 0


_current: contextvars.ContextVar[TraceContext] = contextvars.ContextVar(
    "studyagent_trace", default=TraceContext()
)


def current() -> TraceContext:
    return _current.get()


def new_trace(trace_id: str | None = None) -> str:
    """开启新的 trace（进程启动或新会话），返回 trace_id。

    Web 层在每轮开始时传入会话固定 trace_id，避免线程池复用导致多个会话串 trace。
    """
    ctx = TraceContext() if not trace_id else TraceContext(trace_id=trace_id)
    _current.set(ctx)
    return ctx.trace_id


def new_turn() -> str:
    """开启新一轮对话，返回 turn_id。"""
    ctx = current()
    ctx.turn_id = uuid.uuid4().hex[:8]
    ctx.step = 0
    return ctx.turn_id


def next_step() -> int:
    ctx = current()
    ctx.step += 1
    return ctx.step


def set_step(step: int) -> None:
    current().step = step


@contextmanager
def timed() -> Iterator[dict[str, Any]]:
    """计时上下文：with timed() as t: ... ; t["ms"] 为耗时毫秒。"""
    box: dict[str, Any] = {"ms": 0}
    start = time.perf_counter()
    try:
        yield box
    finally:
        box["ms"] = int((time.perf_counter() - start) * 1000)
