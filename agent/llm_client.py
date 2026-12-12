"""M220 模型客户端：OpenAI 兼容接口 + 可离线回放的脚本客户端。"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Protocol


class ModelError(Exception):
    """模型调用失败（对应 E_MODEL）。"""


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict[str, Any]


@dataclass
class LLMReply:
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: dict[str, Any] = field(default_factory=dict)


class LLMClient(Protocol):
    name: str

    def chat(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None
    ) -> LLMReply: ...


class OpenAIClient:
    """function calling 客户端；失败重试 2 次后抛 ModelError。"""

    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str | None = None,
        temperature: float = 0.2,
        timeout: float = 30.0,
        retries: int = 2,
        list_timeout: float = 10.0,
    ) -> None:
        from openai import OpenAI

        kwargs: dict[str, Any] = {"api_key": api_key, "timeout": timeout}
        if base_url:
            kwargs["base_url"] = base_url
        self._client = OpenAI(**kwargs)
        self.name = model
        self.temperature = temperature
        self.retries = retries
        self.list_timeout = list_timeout

    def list_models(self) -> list[dict[str, Any]]:
        """读取服务商 /v1/models；列表请求用独立短超时，避免拖住页面。"""
        try:
            client = self._client
            if hasattr(client, "with_options"):
                client = client.with_options(timeout=self.list_timeout)
            response = client.models.list()
            models: list[dict[str, Any]] = []
            for raw in getattr(response, "data", None) or []:
                model_id = getattr(raw, "id", None)
                if not model_id:
                    continue
                item: dict[str, Any] = {"id": str(model_id)}
                owned_by = getattr(raw, "owned_by", None)
                created = getattr(raw, "created", None)
                if owned_by:
                    item["owned_by"] = str(owned_by)
                if created is not None:
                    item["created"] = created
                models.append(item)
            return models
        except Exception as exc:  # 网络/鉴权/服务商不支持 /models
            raise ModelError(f"获取模型列表失败：{exc}") from exc

    def chat(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None
    ) -> LLMReply:
        payload: dict[str, Any] = {
            "model": self.name,
            "messages": messages,
            "temperature": self.temperature,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                response = self._client.chat.completions.create(**payload)
                return _parse(response)
            except Exception as exc:  # 网络/限流/服务端错误
                last_error = exc
                if attempt < self.retries:
                    time.sleep(0.8 * (attempt + 1))
        raise ModelError(f"模型调用失败：{last_error}")


def _parse(response: Any) -> LLMReply:
    choice = response.choices[0]
    message = choice.message
    calls: list[ToolCall] = []
    for raw in getattr(message, "tool_calls", None) or []:
        try:
            args = json.loads(raw.function.arguments or "{}")
        except json.JSONDecodeError:
            args = {}
        calls.append(ToolCall(id=raw.id, name=raw.function.name, args=args))
    usage = {}
    if getattr(response, "usage", None) is not None:
        usage = {
            "prompt_tokens": getattr(response.usage, "prompt_tokens", 0),
            "completion_tokens": getattr(response.usage, "completion_tokens", 0),
        }
    return LLMReply(content=message.content or "", tool_calls=calls, usage=usage)


class ScriptedClient:
    """脚本化客户端：按顺序回放预设回复，用于离线评估与测试。"""

    name = "scripted"

    def __init__(self, script: list[LLMReply] | list[dict[str, Any]]) -> None:
        self._script: list[LLMReply] = []
        for step in script:
            if isinstance(step, LLMReply):
                self._script.append(step)
            else:
                calls = [
                    ToolCall(
                        id=call.get("id") or f"call_{index}",
                        name=call["name"],
                        args=call.get("args") or {},
                    )
                    for index, call in enumerate(step.get("tool_calls") or [])
                ]
                self._script.append(
                    LLMReply(content=step.get("content", ""), tool_calls=calls)
                )
        self._index = 0
        self.seen: list[list[dict[str, Any]]] = []

    def chat(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None
    ) -> LLMReply:
        self.seen.append(list(messages))
        if self._index >= len(self._script):
            return LLMReply(content="（脚本已结束）")
        reply = self._script[self._index]
        self._index += 1
        return reply


def list_provider_models(config: Any, client: Any = None) -> list[dict[str, Any]]:
    """列出服务商模型；离线或不可用时返回当前配置模型，调用方决定是否降级提示。"""
    if getattr(config, "offline", False):
        return [{"id": str(config.model), "owned_by": "offline", "offline": True}]
    lister = getattr(client, "list_models", None)
    if callable(lister):
        return lister()
    if not getattr(config, "api_key", ""):
        raise ModelError("没有找到 OPENAI_API_KEY，无法读取模型列表")
    return OpenAIClient(
        api_key=config.api_key,
        model=getattr(config, "model", "gpt-4o-mini"),
        base_url=getattr(config, "base_url", "") or None,
        temperature=getattr(config, "temperature", 0.2),
        timeout=getattr(config, "timeout_seconds", 30.0),
        retries=getattr(config, "retries", 2),
    ).list_models()


def build_client(config: Any) -> LLMClient:
    """按配置选择在线或离线客户端。"""
    if getattr(config, "offline", False):
        from eval.fake_llm import build_offline_client

        return build_offline_client(config)
    if not config.api_key:
        raise ModelError("没有找到 OPENAI_API_KEY，请配置 .env 或使用 --offline 演示模式")
    return OpenAIClient(
        api_key=config.api_key,
        model=config.model,
        base_url=config.base_url,
        temperature=config.temperature,
        timeout=config.timeout_seconds,
        retries=config.retries,
    )
