"""M146 工具展示目录：从 static/data/tools.json 读取，代码里不写死工具文案。

这份 JSON 只负责 Web 展示与“点击填入提示词”；真正的工具白名单/参数校验
仍由 ToolRegistry 负责。加载失败时直接抛错，避免界面悄悄回退到旧文案。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

CATALOG_PATH = Path(__file__).resolve().parent / "static" / "data" / "tools.json"
_REQUIRED = ("name", "title", "description", "prompt")


def load_tools(path: Path | None = None) -> list[dict[str, Any]]:
    target = path or CATALOG_PATH
    raw = json.loads(target.read_text(encoding="utf-8"))
    tools = raw.get("tools") if isinstance(raw, dict) else None
    if not isinstance(tools, list) or not tools:
        raise ValueError("tools.json 缺少非空 tools 列表")
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in tools:
        if not isinstance(item, dict):
            raise ValueError("tools.json 的 tools 项必须是对象")
        missing = [key for key in _REQUIRED if not str(item.get(key) or "").strip()]
        if missing:
            raise ValueError(f"工具 {item.get('name') or '?'} 缺少字段：{','.join(missing)}")
        name = str(item["name"]).strip()
        if name in seen:
            raise ValueError(f"tools.json 工具名重复：{name}")
        seen.add(name)
        result.append(
            {
                "name": name,
                "title": str(item["title"]).strip(),
                "description": str(item["description"]).strip(),
                "write": bool(item.get("write", False)),
                "prompt": str(item["prompt"]).strip(),
                "examples": [str(value) for value in (item.get("examples") or [])],
                "order": int(item.get("order") or 0),
            }
        )
    result.sort(key=lambda item: int(item.get("order") or 0))
    return result
