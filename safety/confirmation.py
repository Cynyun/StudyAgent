"""M610 确认闸门：计划登记、指纹、两阶段确认、一次性写入凭证。

设计要点（见设计文档 6.2）：
- 写入凭证 ApprovalHandle 由编排层注入 ToolContext，不进入模型可见的消息；
- 每个 item_index 只能消费一次；重复调用返回首次结果（幂等）；
- plan_hash 绑定条目，计划一变旧确认立即失效；
- PENDING / APPROVED 超过 TTL 自动转 EXPIRED。
"""
from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from typing import Any, Callable


class PlanState(str, Enum):
    DRAFT = "DRAFT"
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    PARTIAL = "PARTIAL"
    CONSUMED = "CONSUMED"
    REJECTED = "REJECTED"
    SUPERSEDED = "SUPERSEDED"
    EXPIRED = "EXPIRED"


class GateError(Exception):
    """闸门拒绝，code 使用设计文档 5.2 的错误码。"""

    def __init__(self, code: str, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.field = field


@dataclass(frozen=True)
class ApprovalHandle:
    """一次性写入凭证：绑定 plan_id + plan_hash + nonce。"""

    plan_id: str
    plan_hash: str
    nonce: str
    expires_at: datetime
    source: str


@dataclass
class PlanDraft:
    plan_id: str
    plan_hash: str
    items: list[dict[str, Any]]
    budget: int
    horizon: int
    created_at: datetime
    expires_at: datetime
    state: PlanState = PlanState.PENDING
    approved_at: datetime | None = None
    approved_source: str | None = None
    consumed: set[int] = field(default_factory=set)
    created: dict[int, int] = field(default_factory=dict)
    failed: dict[int, str] = field(default_factory=dict)

    def view(self) -> dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "plan_hash": self.plan_hash,
            "state": self.state.value,
            "budget": self.budget,
            "horizon": self.horizon,
            "items": [dict(item) for item in self.items],
        }


def fingerprint(items: list[dict[str, Any]], budget: int, horizon: int) -> str:
    """计划指纹：条目 + 预算 + 窗口的规范化 JSON 的 sha256。"""
    payload = {
        "budget": budget,
        "horizon": horizon,
        "items": [
            {
                "index": int(item.get("index", 0)),
                "title": str(item.get("title", "")),
                "course": str(item.get("course", "")),
                "due_date": str(item.get("due_date", "")),
                "day": str(item.get("day", "")),
                "est_minutes": int(item.get("est_minutes", 0)),
                "priority": str(item.get("priority", "")),
                "source": str(item.get("source", "")),
            }
            for item in items
        ],
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class ConfirmGate:
    """两阶段确认闸门（PENDING → APPROVED → CONSUMED / PARTIAL）。"""

    def __init__(
        self, ttl_seconds: int = 900, now: Callable[[], datetime] | None = None
    ) -> None:
        self.ttl_seconds = ttl_seconds
        self._now = now or (lambda: datetime.now().astimezone())
        self._plans: dict[str, PlanDraft] = {}

    # --- 提议 -------------------------------------------------------
    def propose(
        self, items: list[dict[str, Any]], budget: int, horizon: int
    ) -> PlanDraft:
        now = self._now()
        plan_id = "plan-" + uuid.uuid4().hex[:12]
        draft = PlanDraft(
            plan_id=plan_id,
            plan_hash=fingerprint(items, budget, horizon),
            items=[dict(item) for item in items],
            budget=budget,
            horizon=horizon,
            created_at=now,
            expires_at=now + timedelta(seconds=self.ttl_seconds),
        )
        self._plans[plan_id] = draft
        return draft

    def get(self, plan_id: str | None) -> PlanDraft | None:
        if not plan_id:
            return None
        draft = self._plans.get(plan_id)
        if draft is None:
            return None
        self._expire(draft)
        return draft

    def latest(self) -> PlanDraft | None:
        """最近一个仍可确认的计划（供界面渲染确认提示）。"""
        pending = [
            d
            for d in self._plans.values()
            if self._expire(d) is PlanState.PENDING
        ]
        if not pending:
            return None
        return max(pending, key=lambda d: d.created_at)

    def state(self, plan_id: str) -> PlanState | None:
        draft = self.get(plan_id)
        return draft.state if draft else None

    def _expire(self, draft: PlanDraft) -> PlanState:
        if draft.state in (PlanState.PENDING, PlanState.APPROVED) and self._now() > draft.expires_at:
            draft.state = PlanState.EXPIRED
        return draft.state

    # --- 决策 -------------------------------------------------------
    def approve(self, plan_id: str, source: str, evidence: str = "") -> ApprovalHandle:
        draft = self._require(plan_id)
        if self._expire(draft) is PlanState.EXPIRED:
            raise GateError("E_EXPIRED", "确认已过期，为避免误写，请再确认一次")
        if draft.state is not PlanState.PENDING:
            raise GateError(
                "E_NOT_APPROVED",
                f"计划当前状态为 {draft.state.value}，不能再批准",
            )
        draft.state = PlanState.APPROVED
        draft.approved_at = self._now()
        draft.approved_source = source
        return ApprovalHandle(
            plan_id=draft.plan_id,
            plan_hash=draft.plan_hash,
            nonce=uuid.uuid4().hex,
            expires_at=draft.expires_at,
            source=source,
        )

    def reject(self, plan_id: str, reason: str = "") -> PlanDraft:
        draft = self._require(plan_id)
        if draft.state in (PlanState.PENDING, PlanState.APPROVED):
            draft.state = PlanState.REJECTED
        return draft

    def supersede(self, plan_id: str) -> PlanDraft:
        draft = self._require(plan_id)
        if draft.state in (PlanState.PENDING, PlanState.APPROVED, PlanState.PARTIAL):
            draft.state = PlanState.SUPERSEDED
        return draft

    # --- 凭证校验与消费 ---------------------------------------------
    def verify(
        self, handle: ApprovalHandle | None, plan_id: str | None, item_index: int | None
    ) -> PlanDraft:
        if handle is None:
            raise GateError("E_NOT_APPROVED", "这一步需要你确认后我才写入")
        if not plan_id:
            raise GateError("E_NO_PLAN", "这条待办还没有生成计划，我先列出来给你确认")
        draft = self._require(plan_id)
        if handle.plan_id != plan_id or handle.plan_hash != draft.plan_hash:
            raise GateError("E_PLAN_MISMATCH", "计划已经变了，我重新整理一份再请你确认")
        if self._expire(draft) is PlanState.EXPIRED or self._now() > handle.expires_at:
            raise GateError("E_EXPIRED", "确认已过期，为避免误写，请再确认一次")
        if draft.state not in (PlanState.APPROVED, PlanState.PARTIAL):
            raise GateError("E_NOT_APPROVED", "这一步需要你确认后我才写入")
        if item_index is None or not 0 <= item_index < len(draft.items):
            raise GateError("E_PLAN_MISMATCH", "计划里没有这一条，我重新整理一份")
        return draft

    def created_task_id(self, plan_id: str, item_index: int) -> int | None:
        draft = self.get(plan_id)
        if draft is None:
            return None
        return draft.created.get(item_index)

    def mark_created(self, plan_id: str, item_index: int, task_id: int) -> None:
        draft = self._require(plan_id)
        draft.created[item_index] = task_id
        draft.consumed.add(item_index)

    def mark_failed(self, plan_id: str, item_index: int, code: str) -> None:
        draft = self._require(plan_id)
        draft.failed[item_index] = code

    def finish(self, plan_id: str) -> PlanState:
        """全部条目处理完：无失败 → CONSUMED；有失败 → PARTIAL。"""
        draft = self._require(plan_id)
        if draft.state in (PlanState.REJECTED, PlanState.SUPERSEDED, PlanState.EXPIRED):
            return draft.state
        if draft.failed:
            draft.state = PlanState.PARTIAL
        elif len(draft.created) >= len(draft.items):
            draft.state = PlanState.CONSUMED
        return draft.state

    def remaining(self, plan_id: str) -> list[dict[str, Any]]:
        draft = self._require(plan_id)
        return [i for i in draft.items if int(i["index"]) not in draft.created]

    def _require(self, plan_id: str) -> PlanDraft:
        draft = self._plans.get(plan_id)
        if draft is None:
            raise GateError("E_PLAN_MISMATCH", "计划已经不存在了，我重新整理一份")
        return draft


# -------------------------------------------------------------------
# 确认判定：规则优先；含糊一律不确认（设计文档 6.2 判定表）
# -------------------------------------------------------------------
CONFIRM = "CONFIRM"
REJECT = "REJECT"
MODIFY = "MODIFY"
AMBIGUOUS = "AMBIGUOUS"
NONE = "NONE"

_REJECT_WORDS = ("先别", "不要", "不用", "取消", "别建", "算了", "不建", "拒绝", "cancel")
_MODIFY_WORDS = ("改成", "改为", "挪到", "换到", "调整", "第2条不要", "第 2 条不要", "重新排")
_CONFIRM_WORDS = ("确认", "确定", "同意", "就这样", "按这个来", "创建吧", "开始创建")
_AMBIGUOUS_WORDS = ("好的", "好", "可以", "行", "没问题", "按你的来", "听你的", "随便", "嗯")


def classify(text: str) -> str:
    """把用户回复分类为 CONFIRM / REJECT / MODIFY / AMBIGUOUS / NONE。"""
    raw = (text or "").strip()
    if not raw:
        return NONE
    compact = raw.replace(" ", "")
    if any(word in compact for word in _REJECT_WORDS):
        return REJECT
    if any(word in compact for word in _MODIFY_WORDS):
        return MODIFY
    if any(word in compact for word in _CONFIRM_WORDS):
        return CONFIRM
    if compact in {"y", "yes", "是", "对"}:
        return CONFIRM
    if any(word in compact for word in _AMBIGUOUS_WORDS):
        return AMBIGUOUS
    return NONE
