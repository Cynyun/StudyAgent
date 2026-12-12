"""工具层日期解析：统一 ISO-8601 带时区的 due_at → (due_at, due_date)。"""
from __future__ import annotations

from datetime import datetime

from tools.models import ToolError


def parse_due_at(raw: str | None, now: datetime, field: str = "due_at") -> tuple[str | None, str | None]:
    if not raw:
        return None, None
    text = str(raw).strip()
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise ToolError(
            "E_VALIDATION",
            f"看不懂时间“{raw}”，请用 ISO-8601 格式，例如 2026-12-10T23:59:00+08:00",
            field,
        )
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=now.tzinfo)
    return parsed.isoformat(timespec="seconds"), parsed.date().isoformat()
