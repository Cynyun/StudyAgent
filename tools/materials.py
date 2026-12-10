"""M360 search_materials（选做）：把资料检索业务包装成 LLM 工具。"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from services.material_service import search_materials
from tools.models import ToolContext
from tools.registry import ToolSpec

SCHEMA = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "minLength": 1, "maxLength": 60, "description": "关键词"},
        "course": {"type": "string", "maxLength": 40, "description": "限定课程，可空"},
    },
    "required": ["query"],
}


def _materials_dir(ctx: ToolContext) -> Path:
    return Path(ctx.traces.get("materials_dir") or (ctx.db.path.parent.parent / "materials"))


def handle(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    return search_materials(
        _materials_dir(ctx),
        query=str(args["query"]),
        course=args.get("course"),
    )


SPEC = ToolSpec(
    name="search_materials",
    description="在本地课程资料中按关键词检索，返回文件名、章节与片段（只读）。",
    parameters=SCHEMA,
    handler=handle,
)
