"""M210 Agent 主循环：模型选工具 → 校验 → 调用 → 结果回灌 → 面向用户回答。

安全关键点：
- 写工具只能在本轮持有 ApprovalHandle 时成功；凭证由闸门在用户确认后签发；
- 含糊回复不签发凭证，只追问一次；
- 模型声称"已创建"但本轮没有真实写入时，输出被替换为诚实话术。
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from typing import Any

from agent.context import Conversation
from agent.llm_client import LLMReply, LLMClient, ModelError, ToolCall
from agent.prompts import (
    AMBIGUOUS_NOTICE,
    CONFIRM_NOTICE,
    MANUAL_NOTICE,
    REJECT_NOTICE,
    SUPERSEDED_NOTICE,
    UNVERIFIED_REPLY,
    build_system_prompt,
)
from observability.logger import log_event
from observability.trace import new_turn, next_step, set_step, timed
from safety.confirmation import (
    AMBIGUOUS,
    CONFIRM,
    MODIFY,
    NONE,
    REJECT,
    ApprovalHandle,
    classify,
)
from safety.injection import scan
from tools.models import ToolContext, ToolError
from tools.registry import ToolRegistry
from repositories.db import Database

_CLAIM_PATTERNS = re.compile(r"(已创建|已经创建|创建成功|已加入|已经加入|写入成功|已帮你加)")


class AgentLoop:
    def __init__(
        self,
        registry: ToolRegistry,
        client: LLMClient,
        db: Database,
        gate: Any,
        *,
        today: date | None = None,
        max_steps: int = 8,
        now: Any = None,
    ) -> None:
        self.registry = registry
        self.client = client
        self.gate = gate
        self.today = today or date.today()
        self.max_steps = max_steps
        self._now = now or (lambda: datetime.now().astimezone())
        self.ctx = ToolContext(db=db, gate=gate, today=self.today, now=self._now)
        self.conv = Conversation(
            system_prompt=build_system_prompt(registry.describe(), self.today),
            today=self.today,
            courses=_course_names(db),
        )
        self.pending_write: dict[str, Any] | None = None
        self.last_decision = NONE

    # ------------------------------------------------------------------
    def run_turn(self, text: str) -> str:
        text = (text or "").strip()
        turn_id = new_turn()
        self.ctx.turn_created = []
        log_event("turn_start", turn_id=turn_id, chars=len(text))
        log_event("user_message", turn_id=turn_id, text=text)
        self.conv.clear_notices()

        self._handle_confirmation(text)
        self.conv.note_user_text(text)
        self.conv.add_user(text)

        final = ""
        for step in range(1, self.max_steps + 1):
            set_step(step)
            with timed() as box:
                try:
                    reply = self.client.chat(self.conv.view(), self.registry.schemas())
                except ModelError as exc:
                    log_event("error", turn_id=turn_id, step=step, code="E_MODEL", message=str(exc))
                    final = "模型服务暂时不可用，我没有执行任何操作。可以稍后重试，或用 --offline 走演示流程。"
                    break
            log_event(
                "llm_response",
                turn_id=turn_id,
                step=step,
                tool_calls=[c.name for c in reply.tool_calls],
                duration_ms=box["ms"],
            )

            if not reply.tool_calls:
                final = (reply.content or "").strip()
                self.conv.add_assistant(final)
                break

            self.conv.add_assistant(reply.content, _openai_tool_calls(reply))
            for call in reply.tool_calls:
                envelope = self._dispatch(call)
                self.conv.add_tool_result(call.id, call.name, envelope)
        else:
            log_event("error", turn_id=turn_id, code="E_STEP_LIMIT", message="超过最大步数")
            final = "这个问题需要的步骤太多，我先停下了。可以把需求说小一点，比如只查一门课的作业。"

        final = self._verify_claim(final)
        log_event(
            "turn_end",
            turn_id=turn_id,
            created=len(self.ctx.turn_created),
            decision=self.last_decision,
        )
        self.ctx.approval = None
        return final

    # ------------------------------------------------------------------
    def _dispatch(self, call: ToolCall) -> dict[str, Any]:
        envelope = self.registry.dispatch(call.name, call.args, self.ctx)
        if not envelope.get("ok"):
            error = envelope.get("error", {})
            if call.name == "create_task" and error.get("code") == "E_NOT_APPROVED":
                self.pending_write = {"name": call.name, "args": dict(call.args)}
            log_event(
                "error",
                code=error.get("code"),
                message=error.get("message"),
                tool=call.name,
            )
        return envelope

    def _handle_confirmation(self, text: str) -> None:
        decision = classify(text)
        self.last_decision = decision
        pending = self.gate.latest()

        if pending is not None:
            log_event("confirm_requested", plan_id=pending.plan_id, items=len(pending.items))
            if decision == CONFIRM:
                try:
                    handle = self.gate.approve(
                        pending.plan_id, source="user_text", evidence=text[:50]
                    )
                except Exception as exc:  # 过期等
                    self.conv.add_system(
                        f"系统通知：确认失败（{getattr(exc, 'message', exc)}），请重新生成计划。"
                    )
                    return
                self.ctx.approval = handle
                log_event(
                    "gate_approved",
                    plan_id=pending.plan_id,
                    source=handle.source,
                    items=len(pending.items),
                )
                self.conv.add_system(
                    CONFIRM_NOTICE.format(
                        plan_id=pending.plan_id,
                        count=len(pending.items),
                        items=json.dumps(pending.items, ensure_ascii=False),
                    )
                )
                return
            if decision == REJECT:
                self.gate.reject(pending.plan_id, reason=text[:50])
                log_event("gate_rejected", plan_id=pending.plan_id)
                self.conv.add_system(REJECT_NOTICE.format(plan_id=pending.plan_id))
                return
            if decision == MODIFY:
                self.gate.supersede(pending.plan_id)
                self.conv.add_system(SUPERSEDED_NOTICE.format(plan_id=pending.plan_id))
                return
            if decision == AMBIGUOUS:
                self.conv.add_system(AMBIGUOUS_NOTICE)
                return
            self.conv.add_system(
                f"系统通知：计划 {pending.plan_id} 仍待确认（共 {len(pending.items)} 条），"
                "用户还没有明确同意，不要调用 create_task。"
            )
            return

        if decision == CONFIRM and self.pending_write is not None:
            self._replay_pending_write()

    def _replay_pending_write(self) -> None:
        """上一轮被拒绝的写操作，在用户确认后原样重放一次。"""
        saved = self.pending_write
        self.pending_write = None
        if not saved:
            return
        now = self._now()
        self.ctx.approval = ApprovalHandle(
            plan_id="",
            plan_hash="",
            nonce="manual",
            expires_at=now + timedelta(minutes=1),
            source="user_text",
        )
        envelope = self.registry.dispatch(saved["name"], saved["args"], self.ctx)
        self.conv.add_tool_result("manual_replay", saved["name"], envelope)
        log_event("gate_approved", plan_id="", source="user_text", mode="manual")
        if envelope.get("ok"):
            self.conv.add_system(MANUAL_NOTICE)
        self.ctx.approval = None

    def _verify_claim(self, final: str) -> str:
        """L4 输出检查：没有真实写入却声称创建成功 → 改成诚实话术。"""
        if not final:
            return final
        if self.ctx.turn_created:
            return final
        if _CLAIM_PATTERNS.search(final):
            log_event("error", code="E_CLAIM_UNVERIFIED", message="输出声称已创建但本轮无写入")
            return UNVERIFIED_REPLY
        return final


def _openai_tool_calls(reply: LLMReply) -> list[dict[str, Any]]:
    return [
        {
            "id": call.id,
            "type": "function",
            "function": {"name": call.name, "arguments": json.dumps(call.args, ensure_ascii=False)},
        }
        for call in reply.tool_calls
    ]


def _course_names(db: Database) -> list[str]:
    try:
        rows = db.query("SELECT DISTINCT course FROM assignments")
        return [str(row["course"]) for row in rows]
    except Exception:
        return []
