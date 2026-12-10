"""M710 结构化 JSONL 日志：公共字段、脱敏、截断。

一条日志一行 JSON；公共字段 ts / trace_id / turn_id / step / event。
"""
from __future__ import annotations

import json
import re
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from observability import trace

_SECRET = re.compile(r"sk-[A-Za-z0-9_\-]{6,}")
_MAX_USER_TEXT = 500
_MAX_FIELD = 300


def _clean(value: Any, limit: int = _MAX_FIELD) -> Any:
    if isinstance(value, str):
        value = _SECRET.sub("***", value)
        if len(value) > limit:
            return value[:limit] + f"…(len={len(value)})"
        return value
    if isinstance(value, dict):
        return {str(k): _clean(v, limit) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v, limit) for v in value[:20]]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return _clean(str(value), limit)


class EventLogger:
    """JSONL 事件写入器；文件不可写时降级到 stderr，不影响主流程。"""

    def __init__(self, path: str | Path | None = None, echo: bool = False) -> None:
        self.path = Path(path) if path is not None else None
        self.echo = echo
        self._lock = threading.Lock()
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)

    def log(self, event: str, **fields: Any) -> dict[str, Any]:
        ctx = trace.current()
        record: dict[str, Any] = {
            "ts": datetime.now().astimezone().isoformat(timespec="milliseconds"),
            "trace_id": ctx.trace_id,
            "turn_id": ctx.turn_id,
            "step": ctx.step,
            "event": event,
        }
        for key, value in fields.items():
            record[key] = _clean(value, _MAX_USER_TEXT if key == "text" else _MAX_FIELD)
        line = json.dumps(record, ensure_ascii=False)
        if self.echo:
            print(line, file=sys.stderr)
        if self.path is not None:
            try:
                with self._lock, self.path.open("a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
            except OSError as exc:  # pragma: no cover - 磁盘异常兜底
                print(f"[logger] 写日志失败: {exc}", file=sys.stderr)
        return record


_logger = EventLogger(None)


def configure(path: str | Path | None = None, echo: bool = False) -> EventLogger:
    global _logger
    _logger = EventLogger(path, echo=echo)
    return _logger


def get_logger() -> EventLogger:
    return _logger


def log_event(event: str, **fields: Any) -> dict[str, Any]:
    return _logger.log(event, **fields)
