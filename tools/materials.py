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
        "query": {"type": "string", "minLength": 1, "maxLength": 60, "description": "检索问题或关键词"},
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
        db_path=ctx.db.path,
        settings=ctx.traces.get("rag") or {},
    )


SPEC = ToolSpec(
    name="search_materials",
    description=(
        "在本地课程资料中检索（语义 + 关键词），返回文档 ID、章节、原文片段与出处（只读）。"
        "回答资料问题时应调用本工具；没有命中就如实说没找到，不要编造。"
    ),
    parameters=SCHEMA,
    handler=handle,
)