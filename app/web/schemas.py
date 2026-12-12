"""M144 Web DTO 与错误封套。

只放与 HTTP 边界有关的结构：请求体、统一响应封套、错误码与用户可见文案。
业务 DTO（SessionView / PlanView / TurnView）由 session.py 直接构造 dict，
避免在两层之间重复维护字段。
"""
from __future__ import annotations

import time
import uuid
from typing import Any

from pydantic import BaseModel, Field, field_validator

# 设计文档 6.6：接口层错误 → HTTP 状态 + 用户可见文案
ERROR_STATUS: dict[str, int] = {
    "E_SESSION_NOT_FOUND": 404,
    "E_BUSY": 409,
    "E_VALIDATION": 400,
    "E_PLAN_NOT_FOUND": 404,
    "E_PLAN_MISMATCH": 409,
    "E_EXPIRED": 409,
    "E_NOT_APPROVED": 409,
    "E_MODEL": 502,
    "E_DB": 500,
    "E_INTERNAL": 500,
    "E_FORBIDDEN": 403,
}

ERROR_MESSAGES: dict[str, str] = {
    "E_SESSION_NOT_FOUND": "会话已失效，请刷新页面新建会话",
    "E_BUSY": "上一轮还在处理，请稍候",
    "E_VALIDATION": "输入不合法",
    "E_PLAN_NOT_FOUND": "计划不存在，请刷新",
    "E_PLAN_MISMATCH": "计划已更新，请重新核对",
    "E_EXPIRED": "计划已过期，请重新生成",
    "E_NOT_APPROVED": "该计划当前不能确认",
    "E_MODEL": "模型服务暂时不可用，我没有执行任何操作",
    "E_DB": "写入失败，本次没有创建成功",
    "E_INTERNAL": "服务内部错误，请查看日志",
    "E_FORBIDDEN": "没有权限执行该操作",
}


class AppError(Exception):
    """接口层拒绝：携带 HTTP 状态与错误码，由 server 统一转成封套。"""

    def __init__(
        self,
        code: str,
        message: str | None = None,
        *,
        field: str | None = None,
        status: int | None = None,
    ) -> None:
        self.code = code
        self.message = message or ERROR_MESSAGES.get(code, code)
        self.field = field
        self.status = status if status is not None else ERROR_STATUS.get(code, 500)
        super().__init__(self.message)


class MessageRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)

    @field_validator("text")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        text = (value or "").strip()
        if not text:
            raise ValueError("消息不能为空")
        if len(text) > 2000:
            raise ValueError("消息不能超过 2000 个字")
        return text


class ModelRequest(BaseModel):
    model: str = Field(min_length=1, max_length=200)

    @field_validator("model")
    @classmethod
    def _strip_model(cls, value: str) -> str:
        model = (value or "").strip()
        if not model:
            raise ValueError("模型名不能为空")
        return model


class ConfirmRequest(BaseModel):
    plan_hash: str | None = None


class RejectRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=200)


def new_request_id() -> str:
    return "req-" + uuid.uuid4().hex[:12]


def ok_envelope(data: Any, request_id: str | None = None, started: float | None = None) -> dict[str, Any]:
    return {
        "ok": True,
        "data": data,
        "meta": {
            "request_id": request_id or new_request_id(),
            "duration_ms": _elapsed_ms(started),
        },
    }


def error_envelope(
    code: str,
    message: str | None = None,
    *,
    field: str | None = None,
    request_id: str | None = None,
    started: float | None = None,
) -> dict[str, Any]:
    return {
        "ok": False,
        "error": {
            "code": code,
            "message": message or ERROR_MESSAGES.get(code, code),
            "field": field,
        },
        "meta": {
            "request_id": request_id or new_request_id(),
            "duration_ms": _elapsed_ms(started),
        },
    }


def _elapsed_ms(started: float | None) -> int:
    if started is None:
        return 0
    return int((time.perf_counter() - started) * 1000)