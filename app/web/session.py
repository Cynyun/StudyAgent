"""M143 Web 会话：会话池、轮次锁、运行时状态、transcript 与确认轮调用。

安全边界：
- Web 不直接调用 create_task；写入只能经 AgentLoop + ConfirmGate。
- 确认必须按 plan_id 绑定，不能依赖“最近一个计划”。
"""
from __future__ import annotations

import secrets
import threading
import time
from datetime import datetime
from typing import Any

from agent.capabilities import CapabilityError
from agent.context import NOTICE_PREFIX
from agent.loop import AgentLoop
from app.config import Config
from app.web.schemas import AppError
from app.web.tools_catalog import load_tools
from observability import trace
from repositories import history_repo
from repositories.db import Database
from services.attachment_service import (
    AttachmentError,
    resolve_for_send,
)
from safety.confirmation import GateError, PlanState


def _now() -> datetime:
    return datetime.now().astimezone()


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.isoformat(timespec="seconds")


class WebSession:
    def __init__(
        self,
        session_id: str,
        *,
        config: Config,
        loop: AgentLoop,
        db: Database,
    ) -> None:
        self.session_id = session_id
        self.config = config
        self.loop = loop
        self.db = db
        self.trace_id = session_id[:12]

        self.created_at = _now()
        self.last_active = self.created_at

        self.turn_lock = threading.Lock()
        self._status_lock = threading.RLock()
        self._status: dict[str, Any] = {
            "phase": "idle",
            "current_tool": None,
            "busy": False,
            "started_at": None,
            "last_error": None,
        }
        self._mode = "message"
        self._turn_started_perf: float | None = None

        self.transcript: list[dict[str, Any]] = []
        self._msg_seq = 0
        self._plan_meta: dict[str, dict[str, Any]] = {}
        self._created_task_ids: list[int] = []
        self._history_archived = False

        self._turn_events: list[dict[str, Any]] = []
        self._turn_errors: list[dict[str, Any]] = []

        # 回调只更新内存状态，不能阻塞或抛错影响 Agent
        self.loop.on_tool_event = self._on_tool_event
        self.loop.on_model_event = self._on_model_event

    # ------------------------------------------------------------------
    # 对外操作
    # ------------------------------------------------------------------
    def set_model(self, model: str) -> str:
        """切换当前会话的模型；有轮次在跑时拒绝，避免中途换模型。"""
        if not self.turn_lock.acquire(blocking=False):
            raise AppError("E_BUSY")
        try:
            name = self.loop.set_model(model)
            self.last_active = _now()
            return name
        finally:
            self.turn_lock.release()

    def image_capability(self) -> dict[str, Any]:
        """图片上传后的可发送性；未知时在这里做一次极小探测。"""
        try:
            self.loop.check_image_capability()
            return {"sendable": True, "code": None, "message": None}
        except CapabilityError as exc:
            return {"sendable": False, "code": exc.code, "message": exc.message}

    def run_message(
        self,
        text: str,
        *,
        attachment_ids: list[str] | None = None,
        large_text_ack_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        pending_before = self.loop.gate.latest()
        try:
            inputs = resolve_for_send(
                self.db,
                self.config.attachments_dir,
                self.session_id,
                attachment_ids or [],
                ack_ids=large_text_ack_ids or [],
            )
        except AttachmentError as exc:
            raise AppError(exc.code, exc.message, field=exc.field) from exc
        self._begin_turn("message")
        self._append_message(
            "user",
            text,
            attachments=[
                {
                    "attachment_id": item.attachment_id,
                    "filename": item.filename,
                    "kind": item.kind,
                    "mime": item.mime,
                    "char_count": item.char_count,
                    "page_count": item.page_count,
                }
                for item in inputs
            ],
        )
        try:
            reply = self.loop.run_turn(text, source="ui", attachments=inputs)
            plan_id_for_turn = self._settle_prior_plan(pending_before)
            turn = self._build_turn(
                reply,
                self.loop.last_decision,
                plan_id=plan_id_for_turn,
                attach_plan=plan_id_for_turn is None,
            )
        except GateError as exc:
            self._finish_turn(exc.message)
            raise AppError(exc.code, exc.message, field=exc.field) from exc
        except CapabilityError as exc:
            self._finish_turn(exc.code)
            raise AppError(exc.code, exc.message) from exc
        except Exception as exc:  # pragma: no cover - 兜底映射
            self._finish_turn("E_INTERNAL")
            raise AppError("E_INTERNAL", f"服务内部错误：{exc.__class__.__name__}") from exc
        else:
            self._finish_turn()
            return turn

    def confirm(self, plan_id: str, plan_hash: str | None = None) -> dict[str, Any]:
        self._begin_turn("confirm")
        try:
            reply = self.loop.run_confirmation_turn(
                plan_id,
                source="ui",
                evidence=f"web:{plan_id}",
                expected_hash=plan_hash,
            )
            turn = self._build_turn(reply, "CONFIRM", plan_id=plan_id, attach_plan=False)
        except GateError as exc:
            self._finish_turn(exc.message)
            raise AppError(exc.code, exc.message, field=exc.field) from exc
        except Exception as exc:  # pragma: no cover - 兜底映射
            self._finish_turn("E_INTERNAL")
            raise AppError("E_INTERNAL", f"服务内部错误：{exc.__class__.__name__}") from exc
        else:
            self._finish_turn()
            return turn

    def reject_plan(self, plan_id: str, reason: str | None = None) -> dict[str, Any]:
        if not self.turn_lock.acquire(blocking=False):
            raise AppError("E_BUSY")
        try:
            draft = self.loop.gate.get(plan_id)
            if draft is None:
                raise AppError("E_PLAN_NOT_FOUND")
            self.loop.gate.reject(plan_id, reason=reason or "web:reject")
            plan = self._plan_view(draft, self._plan_meta.get(plan_id))
            self._sync_plan_snapshot(plan)
            self.last_active = _now()
            self._persist_history()
            return plan
        finally:
            self.turn_lock.release()

    def reset(self) -> dict[str, Any]:
        if not self.turn_lock.acquire(blocking=False):
            raise AppError("E_BUSY")
        try:
            pending = self.loop.gate.latest()
            if pending is not None:
                self.loop.gate.reject(pending.plan_id, reason="web:reset")
            elif self.loop.last_plan_id:
                self.loop.gate.reject(self.loop.last_plan_id, reason="web:reset")

            # 先把当前会话归档到历史，再清空内存；旧会话由 manager.reset() 关闭。
            self._refresh_plan_snapshots()
            self._persist_history()
            self._history_archived = True
            self.transcript = []
            self._plan_meta = {}
            self._created_task_ids = []
            self.loop.conv.reset_window()
            self.loop.last_plan_id = None
            self.loop.last_plan_payload = None
            self.loop.ctx.approval = None
            self.loop.clear_pending()
            with self._status_lock:
                self._status.update(
                    {
                        "phase": "idle",
                        "current_tool": None,
                        "busy": False,
                        "started_at": None,
                        "last_error": None,
                    }
                )
            self.last_active = _now()
            return {"session_id": self.session_id, "reset": True}
        finally:
            self.turn_lock.release()

    def close(self) -> None:
        self._persist_history()
        try:
            pending = self.loop.gate.latest()
            if pending is not None:
                self.loop.gate.reject(pending.plan_id, reason="session_closed")
        except Exception:
            pass
        try:
            self.db.close()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # DTO
    # ------------------------------------------------------------------
    def runtime_state(self) -> dict[str, Any]:
        with self._status_lock:
            state = dict(self._status)
        elapsed = 0
        if self._turn_started_perf is not None and state["busy"]:
            elapsed = int((time.perf_counter() - self._turn_started_perf) * 1000)
        elif state.get("elapsed_ms"):
            elapsed = int(state["elapsed_ms"])
        state["elapsed_ms"] = elapsed
        return state

    def session_view(self) -> dict[str, Any]:
        self._refresh_plan_snapshots()
        pending = self.loop.gate.latest()
        pending_view = (
            self._plan_view(pending, self._plan_meta.get(pending.plan_id))
            if pending is not None
            else None
        )
        return {
            "session_id": self.session_id,
            "created_at": _iso(self.created_at),
            "last_active": _iso(self.last_active),
            "today": self.loop.today.isoformat(),
            "model": getattr(self.loop.client, "name", self.config.model),
            "offline": bool(self.config.offline),
            "busy": self.turn_lock.locked(),
            "messages": [self._copy_message(item) for item in self.transcript],
            "pending_plan": pending_view,
            "pending_change": self.loop.pending_change_view(),
            "tools": self._tools(),
            "stats": {
                "messages": len(self.transcript),
                "plans": len(self._plan_meta),
                "created_tasks": len(self._created_task_ids),
            },
        }

    # ------------------------------------------------------------------
    # 轮次
    # ------------------------------------------------------------------
    def _begin_turn(self, mode: str) -> None:
        if not self.turn_lock.acquire(blocking=False):
            raise AppError("E_BUSY")
        self.last_active = _now()
        trace.new_trace(self.trace_id)
        self._mode = mode
        self._turn_events = []
        self._turn_errors = []
        self._turn_started_perf = time.perf_counter()
        with self._status_lock:
            self._status.update(
                {
                    "phase": "confirming" if mode == "confirm" else "thinking",
                    "current_tool": None,
                    "busy": True,
                    "started_at": _iso(self.last_active),
                    "last_error": None,
                    "elapsed_ms": 0,
                }
            )

    def _finish_turn(self, error: str | None = None) -> None:
        elapsed = 0
        if self._turn_started_perf is not None:
            elapsed = int((time.perf_counter() - self._turn_started_perf) * 1000)
        self._turn_started_perf = None
        with self._status_lock:
            self._status.update(
                {
                    "phase": "error" if error else "done",
                    "current_tool": None,
                    "busy": False,
                    "last_error": error,
                    "elapsed_ms": elapsed,
                }
            )
        self.last_active = _now()
        self._persist_history()
        if self.turn_lock.locked():
            self.turn_lock.release()

    def _build_turn(
        self,
        reply: str,
        decision: str,
        *,
        plan_id: str | None = None,
        attach_plan: bool = True,
    ) -> dict[str, Any]:
        plan = self._turn_plan(plan_id)
        created = self._created_tasks()
        duration = 0
        if self._turn_started_perf is not None:
            duration = int((time.perf_counter() - self._turn_started_perf) * 1000)
        turn_id = trace.current().turn_id or ""

        assistant = self._append_message(
            "assistant",
            reply,
            turn_id=turn_id,
            tool_events=list(self._turn_events),
            plan=plan if attach_plan else None,
        )
        if plan is not None and plan.get("plan_id"):
            self._sync_plan_snapshot(plan)
        for task in created:
            task_id = int(task["task_id"])
            if task_id not in self._created_task_ids:
                self._created_task_ids.append(task_id)

        return {
            "turn_id": turn_id,
            "reply": reply,
            "duration_ms": duration,
            "decision": decision,
            "plan": plan,
            "tool_events": list(self._turn_events),
            "created_tasks": created,
            "pending_change": self.loop.pending_change_view(),
            "errors": list(self._turn_errors),
            "message_id": assistant["id"],
        }

    # ------------------------------------------------------------------
    # transcript / plan
    # ------------------------------------------------------------------
    def _append_message(
        self,
        role: str,
        text: str,
        *,
        turn_id: str | None = None,
        tool_events: list[dict[str, Any]] | None = None,
        plan: dict[str, Any] | None = None,
        attachments: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        self._msg_seq += 1
        item = {
            "id": f"m{self._msg_seq}",
            "role": role,
            "text": text,
            "created_at": _iso(_now()),
            "turn_id": turn_id,
            "tool_events": tool_events or [],
            "plan": plan,
            "attachments": attachments or [],
        }
        self.transcript.append(item)
        return item

    def _settle_prior_plan(self, pending_before: Any) -> str | None:
        """处理“用自然语言确认/拒绝”的旧计划：同步快照，并在没有新计划时返回它。"""
        if pending_before is None:
            return None
        draft = self.loop.gate.get(pending_before.plan_id)
        if draft is None or draft.state is PlanState.PENDING:
            return None
        view = self._plan_view(draft, self._plan_meta.get(draft.plan_id))
        self._sync_plan_snapshot(view)
        if self.loop.last_plan_id:
            # 本轮生成了新计划（如 MODIFY），旧卡只更新状态，不再重复挂到新回复上。
            return None
        return draft.plan_id

    def _turn_plan(self, plan_id: str | None = None) -> dict[str, Any] | None:
        pid = plan_id or self.loop.last_plan_id
        if not pid:
            payload = self.loop.last_plan_payload
            if payload is not None and payload.get("plan_id") is None:
                return {
                    "plan_id": None,
                    "plan_hash": None,
                    "state": "EMPTY",
                    "budget_min_per_day": 0,
                    "horizon_days": 0,
                    "created_at": None,
                    "expires_at": None,
                    "approved_at": None,
                    "approved_source": None,
                    "items": [],
                    "assumptions": list(payload.get("assumptions") or []),
                    "excluded": list(payload.get("excluded") or []),
                    "created": {},
                    "failed": {},
                    "remaining": [],
                }
            return None

        draft = self.loop.gate.get(pid)
        if draft is None:
            return None
        meta = self._plan_meta.get(pid)
        if meta is None:
            payload = self.loop.last_plan_payload or {}
            meta = {
                "assumptions": list(payload.get("assumptions") or []),
                "excluded": list(payload.get("excluded") or []),
            }
            self._plan_meta[pid] = meta
        return self._plan_view(draft, meta)

    def _plan_view(self, draft: Any, meta: dict[str, Any] | None) -> dict[str, Any]:
        meta = meta or self._plan_meta.get(draft.plan_id) or {}
        items = [dict(item) for item in draft.items]
        return {
            "plan_id": draft.plan_id,
            "plan_hash": draft.plan_hash,
            "state": draft.state.value,
            "budget_min_per_day": draft.budget,
            "horizon_days": draft.horizon,
            "created_at": _iso(draft.created_at),
            "expires_at": _iso(draft.expires_at),
            "approved_at": _iso(draft.approved_at),
            "approved_source": draft.approved_source,
            "items": items,
            "assumptions": list(meta.get("assumptions") or []),
            "excluded": [dict(item) for item in (meta.get("excluded") or [])],
            "created": {str(key): int(value) for key, value in draft.created.items()},
            "failed": {str(key): str(value) for key, value in draft.failed.items()},
            "remaining": [
                int(item["index"])
                for item in items
                if int(item["index"]) not in draft.created
            ],
        }

    def _sync_plan_snapshot(self, plan: dict[str, Any]) -> None:
        """同一计划的快照在各处保持一致，刷新后不会仍显示旧 PENDING。"""
        plan_id = plan.get("plan_id")
        for item in self.transcript:
            snapshot = item.get("plan")
            if snapshot and snapshot.get("plan_id") == plan_id:
                item["plan"] = plan

    def _refresh_plan_snapshots(self) -> None:
        """刷新会话快照时同步闸门状态（例如 TTL 到期后变为 EXPIRED）。"""
        for item in self.transcript:
            snapshot = item.get("plan")
            plan_id = snapshot.get("plan_id") if snapshot else None
            if not plan_id:
                continue
            draft = self.loop.gate.get(plan_id)
            if draft is None:
                continue
            updated = self._plan_view(draft, self._plan_meta.get(plan_id))
            if snapshot.get("state") != updated.get("state"):
                item["plan"] = updated

    def _created_tasks(self) -> list[dict[str, Any]]:
        ids = [int(value) for value in dict.fromkeys(self.loop.ctx.turn_created)]
        if not ids:
            return []
        placeholders = ",".join("?" for _ in ids)
        try:
            rows = self.db.query(
                "SELECT id, title, course, due_at, priority, status FROM tasks "
                f"WHERE id IN ({placeholders}) AND archived_at IS NULL",
                ids,
            )
        except Exception:
            return []
        by_id = {int(row["id"]): row for row in rows}
        result = []
        for task_id in ids:
            row = by_id.get(task_id)
            if row is None:
                continue
            result.append(
                {
                    "task_id": int(row["id"]),
                    "title": row.get("title"),
                    "course": row.get("course"),
                    "due_at": row.get("due_at"),
                    "priority": row.get("priority"),
                    "status": row.get("status"),
                    "duplicate": False,
                }
            )
        return result

    @staticmethod
    def _is_notice(item: dict[str, Any]) -> bool:
        return (
            item.get("role") == "user"
            and str(item.get("text") or "").startswith(NOTICE_PREFIX)
        )

    def _persist_history(self) -> None:
        """把当前 transcript 快照写入 web_sessions；失败不影响对话本身。"""
        if self._history_archived or not self.transcript:
            return
        # 运行期通知是给模型的内部消息，不应出现在只读历史里。
        visible = [item for item in self.transcript if not self._is_notice(item)]
        if not visible:
            return
        users = [item for item in visible if item.get("role") == "user"]
        title = str(users[0].get("text") if users else "历史对话")
        preview = str(users[-1].get("text") if users else "")
        try:
            history_repo.upsert(
                self.db,
                session_id=self.session_id,
                title=title,
                preview=preview,
                created_at=_iso(self.created_at) or "",
                last_active=_iso(self.last_active) or "",
                message_count=len(visible),
                created_tasks=len(self._created_task_ids),
                transcript=[self._copy_message(item) for item in visible],
            )
        except Exception:
            # 历史是增强能力：数据库异常时对话照常，不把错误抛给用户。
            pass

    def _tools(self) -> list[dict[str, Any]]:
        # 展示文案（标题、说明、点击提示词）只来自 tools.json，不在代码里写死。
        return load_tools()

    def _copy_message(self, item: dict[str, Any]) -> dict[str, Any]:
        attachments = []
        for raw in item.get("attachments") or []:
            attachment = dict(raw)
            attachment_id = str(attachment.get("attachment_id") or "")
            if attachment_id:
                attachment["preview_url"] = (
                    f"/api/sessions/{self.session_id}/attachments/{attachment_id}/preview"
                    f"?token={self.session_id}"
                )
                attachment["download_url"] = (
                    f"/api/sessions/{self.session_id}/attachments/{attachment_id}/download"
                    f"?token={self.session_id}"
                )
            attachments.append(attachment)
        return {
            "id": item["id"],
            "role": item["role"],
            "text": item["text"],
            "created_at": item["created_at"],
            "turn_id": item.get("turn_id"),
            "tool_events": list(item.get("tool_events") or []),
            "plan": item.get("plan"),
            "attachments": attachments,
        }

    # ------------------------------------------------------------------
    # 事件回调（只在内存里更新状态）
    # ------------------------------------------------------------------
    def _on_model_event(self, phase: str, **_: Any) -> None:
        if phase != "start":
            return
        try:
            with self._status_lock:
                self._status["current_tool"] = None
                self._status["phase"] = (
                    "confirming" if self._mode == "confirm" else "thinking"
                )
        except Exception:  # pragma: no cover - 回调不允许影响 Agent
            pass

    def _on_tool_event(
        self,
        phase: str,
        name: str,
        *,
        ok: bool | None = None,
        elapsed_ms: Any = None,
        error: str | None = None,
    ) -> None:
        try:
            at = _iso(_now())
            with self._status_lock:
                if phase == "start":
                    self._turn_events.append(
                        {"seq": len(self._turn_events) + 1, "phase": "start", "tool": name, "at": at}
                    )
                    self._status["current_tool"] = name
                    self._status["phase"] = (
                        "confirming" if self._mode == "confirm" else "tool"
                    )
                    return
                self._turn_events.append(
                    {
                        "seq": len(self._turn_events) + 1,
                        "phase": "end",
                        "tool": name,
                        "ok": bool(ok),
                        "elapsed_ms": int(elapsed_ms or 0),
                        "error": error,
                        "at": at,
                    }
                )
                self._status["current_tool"] = None
                self._status["phase"] = (
                    "confirming" if self._mode == "confirm" else "thinking"
                )
                if not ok:
                    self._turn_errors.append(
                        {"code": error or "E_INTERNAL", "message": error or "", "tool": name}
                    )
        except Exception:  # pragma: no cover
            pass


class WebSessionManager:
    """会话池：每个标签页一个独立 AgentLoop + Database 连接。"""

    def __init__(
        self,
        config: Config,
        *,
        db_path: Any = None,
        client: Any = None,
        ttl_seconds: int = 7200,
        today: Any = None,
    ) -> None:
        from app.assembly import build_loop

        self.config = config
        self.db_path = db_path
        self._build_loop = build_loop
        self._client = client
        self.ttl_seconds = ttl_seconds
        self.today = today
        self._sessions: dict[str, WebSession] = {}
        self._lock = threading.Lock()

    def list_models(self) -> list[dict[str, Any]]:
        """读取服务商模型；离线或客户端不支持时回退到当前配置模型。"""
        from agent.llm_client import list_provider_models

        return list_provider_models(self.config, self._client)

    def create(self) -> WebSession:
        session_id = secrets.token_hex(16)
        loop, db = self._build_loop(
            self.config,
            db_path=self.db_path,
            client=self._client,
            today=self.today,
        )
        session = WebSession(
            session_id, config=self.config, loop=loop, db=db
        )
        with self._lock:
            self._sessions[session_id] = session
        return session

    def get(self, session_id: str) -> WebSession | None:
        with self._lock:
            session = self._sessions.get(session_id)
        if session is not None:
            session.last_active = _now()
        return session

    def reset(self, session_id: str) -> WebSession:
        """归档旧会话（历史只读），再新建一个空会话返回给前端。"""
        with self._lock:
            session = self._sessions.get(session_id)
        if session is None:
            raise AppError("E_SESSION_NOT_FOUND")
        session.reset()
        self.delete(session_id)
        return self.create()

    def delete(self, session_id: str) -> bool:
        with self._lock:
            session = self._sessions.pop(session_id, None)
        if session is None:
            return False
        session.close()
        return True

    def count(self) -> int:
        with self._lock:
            return len(self._sessions)

    def cleanup(self) -> int:
        """回收超过 TTL 且当前没有轮次在跑的会话。"""
        now = _now()
        expired: list[WebSession] = []
        with self._lock:
            for session in list(self._sessions.values()):
                if session.turn_lock.locked():
                    continue
                if (now - session.last_active).total_seconds() >= self.ttl_seconds:
                    self._sessions.pop(session.session_id, None)
                    expired.append(session)
        for session in expired:
            session.close()
        return len(expired)

    def close_all(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for session in sessions:
            session.close()