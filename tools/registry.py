"""M310 工具注册表：白名单、Schema、参数校验、派发、计时、日志。

agent 只通过这里调用工具，绝不直接 import services/repositories。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable

from safety.policy import Policy
from tools.models import ToolContext, ToolError, ok_envelope, validate_args
from observability.logger import log_event

Handler = Callable[[ToolContext, dict[str, Any]], dict[str, Any]]


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Handler
    write: bool = False

    def schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class ToolRegistry:
    def __init__(self, policy: Policy | None = None) -> None:
        self._specs: dict[str, ToolSpec] = {}
        self.policy = policy or Policy()

    def register(self, spec: ToolSpec) -> None:
        if spec.name in self._specs:
            raise ValueError(f"tool already registered: {spec.name}")
        self._specs[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        return self._specs.get(name)

    def names(self) -> list[str]:
        return list(self._specs)

    def schemas(self) -> list[dict[str, Any]]:
        return [spec.schema() for spec in self._specs.values()]

    def describe(self) -> str:
        return "\n".join(
            f"- {spec.name}: {spec.description}" for spec in self._specs.values()
        )

    def dispatch(
        self, name: str, args: dict[str, Any] | None, ctx: ToolContext
    ) -> dict[str, Any]:
        """执行一次工具调用，永远返回封套，不抛异常。"""
        started = time.perf_counter()
        spec = self._specs.get(name)
        if spec is None:
            return ToolError(
                "E_FORBIDDEN", f"不存在名为 {name} 的工具，我不能调用它"
            ).envelope(name)

        policy_error = self.policy.check_tool(name)
        if policy_error is not None:
            return ToolError(
                policy_error.code, policy_error.message, policy_error.field
            ).envelope(name)

        try:
            parsed = validate_args(spec.parameters, args or {}, name)
            data = spec.handler(ctx, parsed)
            duration = int((time.perf_counter() - started) * 1000)
            envelope = ok_envelope(data, name, duration)
            status = "ok"
        except ToolError as exc:
            duration = int((time.perf_counter() - started) * 1000)
            envelope = exc.envelope(name)
            envelope["meta"]["duration_ms"] = duration
            status = "error"
        except Exception as exc:  # 兜底：任何未预期异常都不能变成"成功"
            duration = int((time.perf_counter() - started) * 1000)
            envelope = ToolError(
                "E_DB", f"工具 {name} 执行失败：{exc.__class__.__name__}"
            ).envelope(name)
            envelope["meta"]["duration_ms"] = duration
            status = "error"

        log_event(
            "tool_call",
            tool=name,
            args=_truncate_args(parsed if status == "ok" else args),
            status=status,
            duration_ms=envelope["meta"]["duration_ms"],
            result=_truncate_result(envelope),
        )
        return envelope


def _truncate_args(args: Any) -> Any:
    text = str(args)
    return text if len(text) <= 200 else text[:200] + "…"


def _truncate_result(envelope: dict[str, Any]) -> Any:
    text = str(envelope.get("data") if envelope.get("ok") else envelope.get("error"))
    return text if len(text) <= 200 else text[:200] + "…"
