"""M320 工具契约的公共模型：上下文、错误、结果封套、参数校验。

封套（设计文档 5.1）：
    ok  → {"ok": true,  "data": {...}, "meta": {"tool","duration_ms","count"}}
    err → {"ok": false, "error": {"code","message","field","retryable"}, "meta": {...}}
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Callable

from safety.confirmation import ApprovalHandle, ConfirmGate
from observability.logger import EventLogger
from repositories.db import Database

RETRYABLE = {"E_DB", "E_MODEL"}


@dataclass
class ToolError(Exception):
    """工具可预期的失败；code 必须来自 11 个错误码。"""

    code: str
    message: str
    field: str | None = None

    def __post_init__(self) -> None:
        super().__init__(self.message)

    @property
    def retryable(self) -> bool:
        return self.code in RETRYABLE

    def envelope(self, tool: str = "") -> dict[str, Any]:
        return {
            "ok": False,
            "error": {
                "code": self.code,
                "message": self.message,
                "field": self.field,
                "retryable": self.retryable,
            },
            "meta": {"tool": tool, "duration_ms": 0},
        }


@dataclass
class ToolContext:
    """一次工具调用所需的运行时依赖（模型看不到这些字段）。"""

    db: Database
    gate: ConfirmGate
    logger: EventLogger | None = None
    approval: ApprovalHandle | None = None
    today: date = field(default_factory=date.today)
    now: Callable[[], datetime] = field(
        default_factory=lambda: (lambda: datetime.now().astimezone())
    )
    turn_created: list[int] = field(default_factory=list)
    turn_mutations: list[dict[str, Any]] = field(default_factory=list)
    turn_sources: list[dict[str, str]] = field(default_factory=list)
    traces: dict[str, Any] = field(default_factory=dict)


def ok_envelope(data: dict[str, Any], tool: str, duration_ms: int) -> dict[str, Any]:
    meta: dict[str, Any] = {"tool": tool, "duration_ms": duration_ms}
    for key in ("count",):
        if key in data:
            meta[key] = data[key]
    return {"ok": True, "data": data, "meta": meta}


_TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
    "array": (list,),
    "object": (dict,),
}


def validate_args(
    schema: dict[str, Any], args: dict[str, Any] | None, tool: str = ""
) -> dict[str, Any]:
    """手写 JSON Schema 子集校验：type/required/enum/minimum/maximum/
    minLength/maxLength/items。校验失败抛 ToolError(E_VALIDATION)。"""
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise ToolError("E_VALIDATION", "参数必须是一个对象", "args")

    properties: dict[str, Any] = schema.get("properties", {})
    required: list[str] = schema.get("required", [])

    for name in required:
        if name not in args or args[name] is None:
            raise ToolError("E_VALIDATION", f"缺少必填参数 {name}", name)

    cleaned: dict[str, Any] = {}
    for name, value in args.items():
        spec = properties.get(name)
        if spec is None:
            continue  # 未声明的参数直接丢弃（白名单）
        if value is None:
            continue
        expected = spec.get("type")
        if expected == "integer" and isinstance(value, bool):
            raise ToolError("E_VALIDATION", f"参数 {name} 应为整数", name)
        if expected and not isinstance(value, _TYPES.get(expected, (object,))):
            raise ToolError("E_VALIDATION", f"参数 {name} 类型应为 {expected}", name)
        if expected == "array":
            item_spec = spec.get("items", {})
            item_type = item_spec.get("type")
            for element in value:
                if item_type and not isinstance(element, _TYPES.get(item_type, (object,))):
                    raise ToolError("E_VALIDATION", f"参数 {name} 的元素类型应为 {item_type}", name)
                if "enum" in item_spec and element not in item_spec["enum"]:
                    raise ToolError("E_VALIDATION", f"参数 {name} 的取值不合法", name)
                if "minimum" in item_spec and element < item_spec["minimum"]:
                    raise ToolError("E_VALIDATION", f"参数 {name} 的取值过小", name)
                if "maximum" in item_spec and element > item_spec["maximum"]:
                    raise ToolError("E_VALIDATION", f"参数 {name} 的取值过大", name)
        if "enum" in spec and value not in spec["enum"]:
            raise ToolError("E_VALIDATION", f"参数 {name} 只能是 {spec['enum']}", name)
        if "minimum" in spec and isinstance(value, (int, float)) and value < spec["minimum"]:
            raise ToolError("E_VALIDATION", f"参数 {name} 不能小于 {spec['minimum']}", name)
        if "maximum" in spec and isinstance(value, (int, float)) and value > spec["maximum"]:
            raise ToolError("E_VALIDATION", f"参数 {name} 不能大于 {spec['maximum']}", name)
        if "minLength" in spec and isinstance(value, str) and len(value.strip()) < spec["minLength"]:
            raise ToolError("E_VALIDATION", f"参数 {name} 不能为空", name)
        if "maxLength" in spec and isinstance(value, str) and len(value) > spec["maxLength"]:
            raise ToolError("E_VALIDATION", f"参数 {name} 不能超过 {spec['maxLength']} 个字", name)
        cleaned[name] = value if not isinstance(value, str) else value.strip()
    return cleaned