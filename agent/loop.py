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
from typing import Any, Callable

from agent.attachments import AttachmentInput, build_user_content
from agent.capabilities import (
    FUNCTION_CALLING,
    IMAGE,
    CapabilityError,
    CapabilityStore,
)
from agent.context import Conversation
from agent.llm_client import LLMReply, LLMClient, ModelError, ToolCall
from agent.prompts import (
    AMBIGUOUS_NOTICE,
    CONFIRM_NOTICE,
    MANUAL_NOTICE,
    REJECT_NOTICE,
    SUPERSEDED_NOTICE,
    UNVERIFIED_MATERIAL_REPLY,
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
    GateError,
    PlanState,
    classify,
)
from safety.injection import scan
from tools.models import ToolContext, ToolError
from tools.registry import ToolRegistry
from repositories.db import Database

_CLAIM_PATTERNS = re.compile(
    r"(已创建|已经创建|创建成功|已加入|已经加入|写入成功|已帮你加|"
    r"已更新|已经更新|更新成功|已修改|已经修改|已删除|已经删除|删除成功|已归档)"
)
_MATERIAL_CLAIM = re.compile(
    r"(资料|文档|讲义|教材|课本|书上|笔记)(中|里)?(写|说|提到|指出|介绍|记载|显示)"
)
_MATERIAL_SOURCE = re.compile(r"(根据|依据|按照)(资料|文档|讲义|教材|课本|笔记)")
_CITATION = re.compile(r"\[([^\[\]§]{2,80})\s*§\s*([^\[\]]{1,80})\]")

_WRITE_TOOLS = {
    "create_task",
    "update_task",
    "delete_task",
    "create_assignment",
    "update_assignment",
    "delete_assignment",
}
_DELETE_TOOLS = {"delete_task", "delete_assignment"}
_NEGATIVE_WRITE_CLAIM = re.compile(r"(没有执行任何操作|未执行任何操作|没有修改|未修改|没有创建|未创建|没有删除|未删除)")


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
        on_tool_event: Callable[..., None] | None = None,
        on_model_event: Callable[..., None] | None = None,
        capabilities: CapabilityStore | None = None,
    ) -> None:
        self.registry = registry
        self.client = client
        self.capabilities = capabilities
        self.gate = gate
        self.today = today or date.today()
        self.max_steps = max_steps
        self._now = now or (lambda: datetime.now().astimezone())
        self.on_tool_event = on_tool_event
        self.on_model_event = on_model_event
        self.ctx = ToolContext(db=db, gate=gate, today=self.today, now=self._now)
        self.conv = Conversation(
            system_prompt=build_system_prompt(registry.describe(), self.today),
            today=self.today,
            courses=_course_names(db),
        )
        # 待确认变更：模型一轮可以提出多条写指令，确认后按顺序执行。
        # pending_write 保留为第一条，兼容旧调用方；布尔/列表以 pending_writes 为准。
        self.pending_write: dict[str, Any] | None = None
        self.pending_writes: list[dict[str, Any]] = []
        self._batch_results: list[dict[str, Any]] = []
        self._suppress_pending = False
        self._turn_source = "user_text"
        self._turn_attachments: list[AttachmentInput] = []
        self.last_decision = NONE
        # 最近一轮由 draft_study_plan 产生的计划；供 Web 层按 plan_id 取 PlanView。
        self.last_plan_id: str | None = None
        self.last_plan_payload: dict[str, Any] | None = None

    def set_model(self, model: str) -> str:
        """切换当前客户端模型；只改运行时，不写 .env。"""
        name = (model or "").strip()
        if not name:
            raise ModelError("模型名不能为空")
        if not hasattr(self.client, "name"):
            raise ModelError("当前模型客户端不支持切换模型")
        self.client.name = name
        if self.capabilities is not None:
            self.capabilities.set_client(self.client, model=name)
        log_event("model_changed", model=name)
        return name

    def _ensure_capability(self, capability: str) -> bool:
        """能力未知时探测；明确不支持或探测暂时失败会抛 CapabilityError。"""
        if self.capabilities is None:
            return True
        return self.capabilities.ensure(capability)

    def check_image_capability(self) -> bool:
        """供 Web 上传前判断图片是否可发送；不发送图片时不调用。"""
        return self._ensure_capability(IMAGE)

    def _note_model_failure(self, error: BaseException) -> None:
        if self.capabilities is None:
            return
        message = str(error)
        if any(item.is_image for item in self._turn_attachments):
            self.capabilities.note_failure(IMAGE, message)
        self.capabilities.note_failure(FUNCTION_CALLING, message)

    # ------------------------------------------------------------------
    def _begin_turn(self) -> str:
        """开启一轮：复位轮次状态，但不改动对话内容。"""
        turn_id = new_turn()
        self.last_plan_id = None
        self.last_plan_payload = None
        self.ctx.turn_created = []
        self.ctx.turn_mutations = []
        self.ctx.turn_sources = []
        self.ctx.approval = None
        self._batch_results = []
        self._suppress_pending = False
        self._turn_attachments = []
        self.conv.clear_notices()
        return turn_id

    # ------------------------------------------------------------------
    def run_turn(
        self,
        text: str,
        *,
        source: str = "user_text",
        attachments: list[AttachmentInput] | None = None,
    ) -> str:
        text = (text or "").strip()
        items = list(attachments or [])
        self._turn_source = source
        self._ensure_capability(FUNCTION_CALLING)
        if any(item.is_image for item in items):
            self._ensure_capability(IMAGE)
        turn_id = self._begin_turn()
        self._turn_attachments = items
        log_event(
            "turn_start",
            turn_id=turn_id,
            chars=len(text),
            attachments=len(items),
        )
        log_event("user_message", turn_id=turn_id, text=text)

        # 先记录用户输入，再处理确认：确认后回放的工具调用必须排在用户消息之后，
        # 否则会形成 tool 结果早于确认、甚至孤立 tool 消息的非法序列。
        self.conv.note_user_text(text)
        self.conv.add_user(build_user_content(text, items))
        self._handle_confirmation(text)

        final = self._run_agent_loop(turn_id)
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
    def run_confirmation_turn(
        self,
        plan_id: str,
        *,
        source: str = "ui",
        evidence: str = "",
        expected_hash: str | None = None,
    ) -> str:
        """显式确认轮：按 plan_id 批准并执行写入，不重新 classify。

        Web 的“确认并创建”必须绑定用户眼前那张计划卡；不能依赖 gate.latest()。
        """
        draft = self.gate.get(plan_id)
        if draft is None:
            raise GateError("E_PLAN_NOT_FOUND", "计划不存在，请刷新会话后重试")
        if draft.state is PlanState.EXPIRED:
            raise GateError("E_EXPIRED", "这份计划已过期，请让助理重新生成后再确认")
        if draft.state is not PlanState.PENDING:
            raise GateError(
                "E_NOT_APPROVED", f"计划当前状态为 {draft.state.value}，不能再确认"
            )
        if expected_hash and expected_hash != draft.plan_hash:
            raise GateError("E_PLAN_MISMATCH", "计划已更新，请重新核对后再确认")

        self._ensure_capability(FUNCTION_CALLING)
        turn_id = self._begin_turn()
        self.clear_pending()
        log_event("turn_start", turn_id=turn_id, chars=0, mode="confirm")
        handle = self.gate.approve(
            plan_id, source=source, evidence=evidence or f"web:{plan_id}"
        )
        self.ctx.approval = handle
        self.last_decision = CONFIRM
        self.last_plan_id = plan_id
        self.last_plan_payload = {
            "plan_id": plan_id,
            "assumptions": [],
            "excluded": [],
        }
        log_event(
            "gate_approved",
            plan_id=plan_id,
            source=handle.source,
            items=len(draft.items),
            mode="explicit",
        )
        self.conv.add_system(
            CONFIRM_NOTICE.format(
                plan_id=plan_id,
                count=len(draft.items),
                items=json.dumps(draft.items, ensure_ascii=False),
            )
        )

        final = self._run_agent_loop(turn_id)
        final = self._verify_claim(final)
        log_event(
            "turn_end",
            turn_id=turn_id,
            created=len(self.ctx.turn_created),
            decision=self.last_decision,
            mode="confirm",
        )
        self.ctx.approval = None
        return final

    # ------------------------------------------------------------------
    def _run_agent_loop(self, turn_id: str) -> str:
        final = ""
        for step in range(1, self.max_steps + 1):
            set_step(step)
            self._emit_model_event("start", step=step)
            try:
                with timed() as box:
                    try:
                        reply = self.client.chat(self.conv.view(), self.registry.schemas())
                    except ModelError as exc:
                        log_event("error", turn_id=turn_id, step=step, code="E_MODEL", message=str(exc))
                        self._note_model_failure(exc)
                        final = self._fallback_after_writes() or (
                            "模型服务暂时不可用，我没有执行任何操作。可以稍后重试，或用 --offline 走演示流程。"
                        )
                        break
            finally:
                self._emit_model_event("end", step=step)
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

        return final

    # ------------------------------------------------------------------
    def _dispatch(self, call: ToolCall) -> dict[str, Any]:
        self._emit_tool_event("start", call.name)
        envelope = self.registry.dispatch(call.name, call.args, self.ctx)
        ok = bool(envelope.get("ok"))
        error = (envelope.get("error") or {}).get("code") if not ok else None
        self._emit_tool_event(
            "end",
            call.name,
            ok=ok,
            elapsed_ms=(envelope.get("meta") or {}).get("duration_ms"),
            error=error,
        )
        if ok and call.name in _WRITE_TOOLS:
            # 任意一次真实写入成功，旧的待确认操作就失效，避免重复执行
            self.clear_pending()
        if call.name == "draft_study_plan" and envelope.get("ok"):
            data = envelope.get("data") or {}
            self.last_plan_id = data.get("plan_id")
            self.last_plan_payload = {
                "plan_id": data.get("plan_id"),
                "assumptions": list(data.get("assumptions") or []),
                "excluded": list(data.get("excluded") or []),
            }
        if call.name == "search_materials" and envelope.get("ok"):
            data = envelope.get("data") or {}
            for hit in data.get("hits") or []:
                source = {
                    "doc_id": str(hit.get("doc_id") or ""),
                    "section": str(hit.get("section") or ""),
                }
                if source["doc_id"] and source not in self.ctx.turn_sources:
                    self.ctx.turn_sources.append(source)
        if not envelope.get("ok"):
            error = envelope.get("error", {})
            if (
                call.name in _WRITE_TOOLS
                and error.get("code") == "E_NOT_APPROVED"
                and not self._suppress_pending
            ):
                self._remember_pending(call)
            log_event(
                "error",
                code=error.get("code"),
                message=error.get("message"),
                tool=call.name,
            )
        return envelope

    def _emit_tool_event(self, phase: str, name: str, **fields: Any) -> None:
        if self.on_tool_event is not None:
            self.on_tool_event(phase, name, **fields)

    def _emit_model_event(self, phase: str, **fields: Any) -> None:
        if self.on_model_event is not None:
            self.on_model_event(phase, **fields)

    def _pending_summary(self, name: str, args: dict[str, Any]) -> str:
        if name == "create_task":
            return f"创建待办：{args.get('title', '')}"
        if name == "update_task":
            return f"修改任务 #{args.get('task_id', '?')}"
        if name == "delete_task":
            return f"删除任务 #{args.get('task_id', '?')}"
        if name == "create_assignment":
            return (
                f"新增作业：{args.get('title', '')}"
                f"（{args.get('course', '')}）"
            )
        if name == "update_assignment":
            return f"修改作业 #{args.get('assignment_id', '?')}"
        if name == "delete_assignment":
            return f"删除作业 #{args.get('assignment_id', '?')}"
        return f"执行 {name}"

    def clear_pending(self) -> None:
        """清空待确认变更（含兼容字段 pending_write）。"""
        self.pending_write = None
        self.pending_writes = []

    def _remember_pending(self, call: ToolCall) -> None:
        """收集本轮所有被闸门拒绝的写指令，形成一次性确认的批次。"""
        now = self._now()
        if self.pending_writes:
            try:
                expires = datetime.fromisoformat(str(self.pending_writes[0]["expires_at"]))
                if now > expires:
                    self.clear_pending()
            except (KeyError, ValueError):
                self.clear_pending()
        action = {
            "name": call.name,
            "args": dict(call.args),
            "summary": self._pending_summary(call.name, call.args),
            "kind": "delete" if call.name in _DELETE_TOOLS else (
                "update" if call.name.startswith("update_") else "create"
            ),
            "requires_phrase": call.name in _DELETE_TOOLS,
            "created_at": now.isoformat(timespec="seconds"),
            "expires_at": (now + timedelta(minutes=5)).isoformat(timespec="seconds"),
        }
        key = json.dumps(
            {"name": action["name"], "args": action["args"]},
            sort_keys=True,
            ensure_ascii=False,
        )
        existing = {
            json.dumps({"name": a["name"], "args": a["args"]}, sort_keys=True, ensure_ascii=False)
            for a in self.pending_writes
        }
        if key in existing:
            return
        self.pending_writes.append(action)
        self.pending_write = self.pending_writes[0]
        log_event(
            "pending_change",
            tool=action["name"],
            count=len(self.pending_writes),
            requires_phrase=action["requires_phrase"],
        )

    def pending_change_view(self) -> dict[str, Any] | None:
        """给 Web/CLI 渲染的待确认变更批次；过期即丢弃，避免陈旧确认。"""
        if not self.pending_writes:
            return None
        now = self._now()
        alive: list[dict[str, Any]] = []
        for action in self.pending_writes:
            try:
                expires = datetime.fromisoformat(str(action["expires_at"]))
            except (KeyError, ValueError):
                continue
            if now <= expires:
                alive.append(action)
        if not alive:
            self.clear_pending()
            return None
        self.pending_writes = alive
        self.pending_write = alive[0]
        actions = [
            {
                "tool": a["name"],
                "summary": a["summary"],
                "kind": a["kind"],
                "requires_phrase": bool(a["requires_phrase"]),
            }
            for a in alive
        ]
        requires_phrase = any(a["requires_phrase"] for a in alive)
        if len(actions) == 1:
            summary = actions[0]["summary"]
            kind = actions[0]["kind"]
        else:
            summary = "共 " + str(len(actions)) + " 项变更：\n" + "\n".join(
                str(i + 1) + ". " + a["summary"] for i, a in enumerate(actions)
            )
            if requires_phrase:
                kind = "delete"
            elif all(a["kind"] == "create" for a in actions):
                kind = "create"
            elif all(a["kind"] == "update" for a in actions):
                kind = "update"
            else:
                kind = "batch"
        return {
            "tool": actions[0]["tool"],
            "summary": summary,
            "kind": kind,
            "requires_phrase": requires_phrase,
            "count": len(actions),
            "actions": actions,
            "created_at": alive[0]["created_at"],
            "expires_at": alive[0]["expires_at"],
        }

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

        pending_change = self.pending_change_view()
        if pending_change is None:
            return
        compact = (text or "").replace(" ", "")
        if decision == CONFIRM:
            if pending_change["requires_phrase"] and "确认删除" not in compact:
                self.conv.add_system(
                    "系统通知：这批变更包含删除，必须明确回复“确认删除”，或点击界面上的“确认删除”按钮；"
                    "只说“确认/好的”不会执行。"
                )
                return
            self._replay_pending_writes()
            return
        if decision == REJECT:
            self.clear_pending()
            self.conv.add_system("系统通知：用户取消了这批变更，没有写入任何数据。")
            return
        if decision == MODIFY:
            self.clear_pending()
            self.conv.add_system(
                "系统通知：用户想改需求，旧变更已取消；请按新需求重新提出方案。"
            )
            return
        if decision == AMBIGUOUS:
            self.conv.add_system(AMBIGUOUS_NOTICE)
            return

    def _replay_pending_writes(self) -> None:
        """用户确认后，按顺序重放这批写指令，并把每条结果回灌给模型。

        关键：先行补一条 assistant.tool_calls，再逐条追加 tool 结果。否则
        DeepSeek/OpenAI 会以 "tool must be a response to a preceding tool_calls"
        直接 400，模型永远看不到执行结果。
        """
        saved = list(self.pending_writes)
        self.clear_pending()
        if not saved:
            return
        now = self._now()
        for action in saved:
            try:
                expires = datetime.fromisoformat(str(action.get("expires_at")))
            except (TypeError, ValueError):
                expires = now + timedelta(minutes=1)
            if now > expires:
                self.conv.add_system("系统通知：这批确认已过期，请重新提出变更。")
                return

        handle = ApprovalHandle(
            plan_id="",
            plan_hash="",
            nonce="manual",
            expires_at=now + timedelta(minutes=1),
            source=self._turn_source,
        )
        self.ctx.approval = handle
        self._batch_results = []
        self._suppress_pending = True
        stamp = str(int(now.timestamp()))
        calls = [
            ToolCall(
                id="replay-" + stamp + "-" + str(index),
                name=action["name"],
                args=action["args"],
            )
            for index, action in enumerate(saved)
        ]
        payload = [
            {
                "id": call.id,
                "type": "function",
                "function": {
                    "name": call.name,
                    "arguments": json.dumps(call.args, ensure_ascii=False),
                },
            }
            for call in calls
        ]
        self.conv.add_assistant("已确认，开始按顺序执行这批变更。", payload)
        log_event(
            "gate_approved",
            plan_id="",
            source=self._turn_source,
            mode="manual_batch",
            count=len(calls),
        )
        for call, action in zip(calls, saved):
            envelope = self._dispatch(call)
            self.conv.add_tool_result(call.id, call.name, envelope)
            self._batch_results.append({"action": action, "envelope": envelope})
        self.ctx.approval = None
        # 本轮后续只允许总结/只读核对；模型若再尝试写，不应生成新的待确认批次。
        self._suppress_pending = True
        self.conv.add_system(MANUAL_NOTICE)

    def _fallback_after_writes(self) -> str:
        """模型失败时的确定性兜底；本轮已有写入时不得说“没有执行”。"""
        if self._batch_results:
            return self._format_batch_results(self._batch_results)
        if self.ctx.turn_created:
            ids = "、".join("#" + str(i) for i in self.ctx.turn_created)
            return "已创建待办：" + ids + "；模型服务暂时不可用，未能生成详细说明。"
        if self.ctx.turn_mutations:
            rows = [
                str(item.get("tool") or "写入")
                + " "
                + str(item.get("entity") or "")
                + " #"
                + str(item.get("entity_id") or "?")
                for item in self.ctx.turn_mutations
            ]
            return "本轮已执行：" + "；".join(rows) + "。模型服务暂时不可用，未能生成详细说明。"
        return ""

    def _format_batch_results(self, results: list[dict[str, Any]]) -> str:
        lines: list[str] = []
        ok_count = 0
        for item in results:
            action = item.get("action") or {}
            envelope = item.get("envelope") or {}
            summary = str(action.get("summary") or action.get("name") or "变更")
            if not envelope.get("ok"):
                error = envelope.get("error") or {}
                code = str(error.get("code") or "E_UNKNOWN")
                message = str(error.get("message") or "").strip()
                suffix = "（" + message + "）" if message else ""
                lines.append(summary + " 失败：" + code + suffix)
                continue
            ok_count += 1
            lines.append(self._describe_ok_result(action, envelope))
        header = "已按确认顺序执行 " + str(len(results)) + " 项，成功 " + str(ok_count) + " 项："
        return header + "\n" + "\n".join(lines)

    def _describe_ok_result(self, action: dict[str, Any], envelope: dict[str, Any]) -> str:
        name = str(action.get("name") or "")
        summary = str(action.get("summary") or name)
        data = envelope.get("data") or {}
        if name == "update_task":
            task_id = data.get("task_id") or (data.get("after") or {}).get("id")
            before = data.get("before") or {}
            after = data.get("after") or {}
            changed = []
            for key in ("title", "course", "due_at", "priority", "status"):
                if key in after and before.get(key) != after.get(key):
                    changed.append(key + "：" + str(before.get(key)) + " → " + str(after.get(key)))
            detail = "；".join(changed) if changed else "字段无变化"
            return "已更新任务 #" + str(task_id) + "（" + detail + "）"
        if name == "delete_task":
            task_id = data.get("task_id")
            return "已删除任务 #" + str(task_id) + "（软删除）"
        if name == "create_task":
            task_id = data.get("task_id")
            if data.get("duplicate"):
                return "未重复创建：" + summary + "（已存在 #" + str(data.get("existing_id")) + "）"
            return "已创建待办 #" + str(task_id) + "：" + str(data.get("title") or summary)
        if name == "update_assignment":
            assignment_id = data.get("assignment_id")
            return "已更新作业 #" + str(assignment_id)
        if name == "delete_assignment":
            assignment_id = data.get("assignment_id")
            return "已删除作业 #" + str(assignment_id) + "（软删除）"
        if name == "create_assignment":
            assignment_id = data.get("assignment_id")
            return "已新增作业 #" + str(assignment_id)
        return summary + " 成功"

    def _verify_claim(self, final: str) -> str:
        """L4 输出检查：无写入却声称创建、无来源却声称资料内容 → 改成诚实话术。"""
        if not final:
            return final
        if not (self.ctx.turn_created or self.ctx.turn_mutations) and _CLAIM_PATTERNS.search(
            final
        ):
            log_event("error", code="E_CLAIM_UNVERIFIED", message="输出声称已写入但本轮无写入")
            return UNVERIFIED_REPLY
        if (self.ctx.turn_created or self.ctx.turn_mutations) and _NEGATIVE_WRITE_CLAIM.search(
            final
        ):
            replacement = self._fallback_after_writes()
            if replacement:
                log_event(
                    "error",
                    code="E_CLAIM_UNVERIFIED",
                    message="本轮已有写入但回复声称没有执行，已替换为真实结果",
                )
                return replacement
        if self._material_claim_invalid(final):
            self.ctx.traces["claimed"] = int(self.ctx.traces.get("claimed") or 0) + 1
            log_event(
                "error",
                code="E_CLAIM_UNVERIFIED",
                message="输出声称资料内容但引用不属于本轮检索结果",
            )
            return UNVERIFIED_MATERIAL_REPLY
        return final

    def _material_claim_invalid(self, final: str) -> bool:
        citations = _CITATION.findall(final)
        wants_source = bool(_MATERIAL_CLAIM.search(final) or _MATERIAL_SOURCE.search(final))
        if not citations and not wants_source:
            return False
        if not self.ctx.turn_sources:
            return True
        if wants_source and not citations:
            return True
        for doc_id, section in citations:
            doc_id = doc_id.strip()
            section = section.strip()
            matched = [
                source
                for source in self.ctx.turn_sources
                if source["doc_id"] == doc_id
            ]
            if not matched:
                return True
            if section and not any(
                _section_matches(section, source["section"]) for source in matched
            ):
                return True
        return False


def _section_matches(cited: str, actual: str) -> bool:
    left = re.sub(r"\s+", "", cited).lower()
    right = re.sub(r"\s+", "", actual).lower()
    return bool(left and right and (left in right or right in left))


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
        rows = db.query(
            "SELECT DISTINCT course FROM assignments "
            "WHERE user_id='local' AND archived_at IS NULL"
        )
        return [str(row["course"]) for row in rows]
    except Exception:
        return []
