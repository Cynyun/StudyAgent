"""M221 模型能力表：按 model+provider 记录模态/FC/上下文，必要时做极小探测。

配置只写项目内的 config/model_capabilities.json；能力未知时由调用方决定是否探测。
能力失败分两类：
- 明确不支持：写入 false；
- 超时/限流/5xx/鉴权：标 degraded，不能误判成“不支持”。
"""
from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from observability.logger import log_event

TEXT = "text"
IMAGE = "image"
FUNCTION_CALLING = "function_calling"

CAPABILITY_LABELS = {
    TEXT: "文本",
    IMAGE: "图片",
    FUNCTION_CALLING: "工具调用",
}

_UNSUPPORTED_MARKERS = (
    "does not support",
    "not support",
    "unsupported",
    "invalid content type",
    "image input",
    "vision",
    "multimodal",
)
_TOOL_MARKERS = ("tool", "function call", "function_call", "tool_choice")


class CapabilityError(Exception):
    """能力不可用/未知；code 直接映射到 Web 错误封套。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def model_key(base_url: str | None, model: str) -> str:
    base = (base_url or "").strip().rstrip("/")
    return f"{base}|{model}" if base else str(model)


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class CapabilityStore:
    """JSON 能力表的读写与探测；单进程内用锁串行化。"""

    def __init__(
        self,
        path: str | Path,
        *,
        client: Any = None,
        base_url: str | None = None,
        model: str | None = None,
        offline: bool = False,
    ) -> None:
        self.path = Path(path)
        self.client = client
        self.base_url = (base_url or getattr(client, "base_url", "") or "").strip()
        self.model = (model or getattr(client, "name", "") or "").strip()
        self.offline = bool(offline)
        self._lock = threading.RLock()
        self._data = self._load()

    # --- 读写 -------------------------------------------------------
    def _default(self) -> dict[str, Any]:
        return {"version": 1, "updated_at": _now(), "models": {}}

    def _load(self) -> dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("models"), dict):
                return data
        except Exception:
            pass
        return self._default()

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._data["updated_at"] = _now()
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(
            json.dumps(self._data, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        tmp.replace(self.path)

    def key(self) -> str:
        return model_key(self.base_url, self.model)

    def set_client(self, client: Any, *, model: str | None = None) -> None:
        with self._lock:
            self.client = client
            self.model = (model or getattr(client, "name", self.model) or "").strip()
            self.base_url = (getattr(client, "base_url", self.base_url) or "").strip()

    def set_model(self, model: str) -> None:
        with self._lock:
            self.model = (model or "").strip()

    def entry(self, key: str | None = None) -> dict[str, Any]:
        with self._lock:
            models = self._data["models"]
            name = key or self.key()
            item = models.get(name)
            if not isinstance(item, dict):
                item = {
                    "modalities": {TEXT: True, IMAGE: None},
                    FUNCTION_CALLING: None,
                    "context_window": None,
                    "max_output_tokens": None,
                    "status": "unknown",
                    "source": "unknown",
                    "last_checked_at": None,
                    "last_success_at": None,
                    "last_error": None,
                }
                models[name] = item
            item.setdefault("modalities", {})
            item["modalities"].setdefault(TEXT, True)
            item["modalities"].setdefault(IMAGE, None)
            item.setdefault(FUNCTION_CALLING, None)
            return item

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            item = dict(self.entry())
            item["model_key"] = self.key()
            item["model"] = self.model
            item["base_url"] = self.base_url
            return json.loads(json.dumps(item, ensure_ascii=False))

    def _value(self, item: dict[str, Any], capability: str) -> bool | None:
        if capability == FUNCTION_CALLING:
            return item.get(FUNCTION_CALLING)
        return (item.get("modalities") or {}).get(capability)

    def _set_value(
        self,
        item: dict[str, Any],
        capability: str,
        value: bool | None,
        *,
        source: str,
        error: str | None = None,
        status: str | None = None,
    ) -> None:
        if capability == FUNCTION_CALLING:
            item[FUNCTION_CALLING] = value
        else:
            item.setdefault("modalities", {})[capability] = value
        item["source"] = source
        item["last_checked_at"] = _now()
        item["last_error"] = error
        if status:
            item["status"] = status
        elif value is True:
            item["status"] = "known"
            item["last_success_at"] = _now()
        elif value is False:
            item["status"] = "known"
        else:
            item["status"] = "degraded"
        # 离线/脚本客户端的 assumed 结果只是本次进程的推断，不污染真实能力表。
        if not (self.offline and source == "assumed"):
            self._save()

    # --- 探测/判定 ---------------------------------------------------
    def ensure(self, capability: str, *, allow_probe: bool = True) -> bool:
        """返回能力是否可用；未知时尝试探测，失败抛 CapabilityError。"""
        with self._lock:
            item = self.entry()
            value = self._value(item, capability)
            if value is not None:
                if value:
                    return True
                raise CapabilityError(
                    "E_CAPABILITY_UNSUPPORTED",
                    self._unsupported_message(capability),
                )

            # 离线/脚本客户端没有真实探测能力：文本可用，图片不可用。
            if self.offline or not allow_probe or not callable(
                getattr(self.client, "probe_capability", None)
            ):
                if capability == TEXT:
                    self._set_value(item, capability, True, source="assumed")
                    return True
                if capability == FUNCTION_CALLING:
                    self._set_value(item, capability, True, source="assumed")
                    return True
                if capability == IMAGE:
                    self._set_value(
                        item,
                        capability,
                        False,
                        source="assumed",
                        error="离线模式没有视觉能力",
                    )
                    raise CapabilityError(
                        "E_CAPABILITY_UNSUPPORTED",
                        self._unsupported_message(capability),
                    )
                raise CapabilityError(
                    "E_CAPABILITY_UNKNOWN",
                    f"当前客户端无法探测{CAPABILITY_LABELS.get(capability, capability)}能力，"
                    "请切换到支持该能力的模型后再试。",
                )

            try:
                status, detail = self.client.probe_capability(capability)
            except Exception as exc:  # 探测方法自身不应把网络异常抛穿
                status, detail = "unknown", f"{exc.__class__.__name__}: {exc}"

            if status == "supported":
                self._set_value(item, capability, True, source="probe")
                log_event("capability_probe", capability=capability, ok=True, model=self.model)
                return True
            if status == "unsupported":
                self._set_value(item, capability, False, source="probe", error=detail)
                log_event(
                    "capability_probe",
                    capability=capability,
                    ok=False,
                    model=self.model,
                    detail=detail[:200],
                )
                raise CapabilityError(
                    "E_CAPABILITY_UNSUPPORTED",
                    self._unsupported_message(capability),
                )

            self._set_value(
                item,
                capability,
                None,
                source="probe",
                error=detail,
                status="degraded",
            )
            log_event(
                "capability_probe",
                capability=capability,
                ok=False,
                model=self.model,
                detail=detail[:200],
            )
            raise CapabilityError(
                "E_CAPABILITY_UNKNOWN",
                f"暂时无法确认模型的{CAPABILITY_LABELS.get(capability, capability)}能力："
                f"{detail or '探测失败'}。请稍后重试。",
            )

    def note_failure(self, capability: str, message: str) -> bool:
        """真实调用失败后更新能力表；只有明确不支持才降为 false。"""
        text = (message or "").lower()
        if not text:
            return False
        markers = _TOOL_MARKERS if capability == FUNCTION_CALLING else _UNSUPPORTED_MARKERS
        if not any(marker in text for marker in markers):
            return False
        with self._lock:
            item = self.entry()
            self._set_value(
                item,
                capability,
                False,
                source="runtime",
                error=(message or "")[:300],
            )
            log_event(
                "capability_invalidated",
                capability=capability,
                model=self.model,
                detail=(message or "")[:200],
            )
            return True

    @staticmethod
    def _unsupported_message(capability: str) -> str:
        label = CAPABILITY_LABELS.get(capability, capability)
        return (
            f"当前模型不支持{label}能力。附件仍已保存，"
            "请切换到支持该能力的模型后再发送。"
        )
