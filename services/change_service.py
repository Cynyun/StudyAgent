"""M450 变更审计：任务/作业的创建、更新、删除统一留痕。"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from uuid import uuid4

from repositories.db import Database


def _json(value: Any) -> str | None:
    if value is None:
        return None
    # Row 转出来的值都是基础类型；default=str 兜底 date/datetime
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def record_change(
    db: Database,
    *,
    entity_type: str,
    entity_id: int,
    action: str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
    confirm_source: str,
    confirmed_at: str | None = None,
    change_id: str | None = None,
) -> str:
    """写一条 change_audit，返回 change_id。调用方负责事务边界。"""
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    cid = change_id or f"chg-{uuid4().hex[:12]}"
    db.execute(
        "INSERT INTO change_audit (change_id, entity_type, entity_id, action, "
        "before_json, after_json, confirm_source, confirmed_at, created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        [
            cid,
            entity_type,
            int(entity_id),
            action,
            _json(before),
            _json(after),
            confirm_source,
            confirmed_at or now,
            now,
        ],
    )
    return cid
