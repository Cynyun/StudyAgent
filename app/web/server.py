"""M141 FastAPI 路由：HTTP 封套、异常映射、静态资源与安全响应头。

约定（见 docs/Web界面设计.md 第 6 节）：
- 所有接口返回 {ok, data, meta} 或 {ok:false, error, meta}；
- 会话一律通过 X-Session-Id 头绑定，不使用 Cookie；
- 阻塞的 Agent 轮次用同步路由跑在线程池里，/state 始终可响应。
"""
from __future__ import annotations

import time
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.assembly import build_registry, prepare_database
from app.config import Config
from app.web.schemas import (
    AppError,
    ConfirmRequest,
    MessageRequest,
    ModelRequest,
    RejectRequest,
    error_envelope,
    ok_envelope,
)
from app.web.session import WebSession, WebSessionManager
from app.web.tools_catalog import load_tools
from agent.llm_client import ModelError
from observability.logger import log_event
from repositories import history_repo
from repositories.db import Database
from safety.confirmation import GateError
from services.assignment_service import query_assignments
from services.task_service import query_tasks, sort_tasks

_PACKAGE_DIR = Path(__file__).resolve().parent
_STATIC_DIR = _PACKAGE_DIR / "static"
_INDEX_FILE = _STATIC_DIR / "index.html"
_MAX_BODY_BYTES = 8 * 1024

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; font-src 'self'; connect-src 'self'; "
        "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
}


def _require_session(request: Request, sid: str) -> WebSession:
    header = (request.headers.get("x-session-id") or "").strip()
    if not header or header != sid:
        raise AppError("E_SESSION_NOT_FOUND")
    manager: WebSessionManager = request.app.state.manager
    session = manager.get(sid)
    if session is None:
        raise AppError("E_SESSION_NOT_FOUND")
    return session


def _registry_tools() -> list[dict[str, Any]]:
    """工具展示以 JSON 为唯一来源；同时校验它与真实 ToolRegistry 完全同步。"""
    tools = load_tools()
    registry = build_registry()
    names = set(registry.names())
    catalog_names = {item["name"] for item in tools}
    if catalog_names != names:
        missing = sorted(names - catalog_names)
        extra = sorted(catalog_names - names)
        raise ValueError(f"tools.json 与工具注册表不一致：缺少 {missing}，多出 {extra}")
    for item in tools:
        spec = registry.get(item["name"])
        if spec is None or bool(spec.write) != bool(item["write"]):
            raise ValueError(f"tools.json 的 write 标志与注册表不一致：{item['name']}")
    return tools


def create_app(
    config: Config,
    *,
    db_path: Any = None,
    client: Any = None,
    ttl_seconds: int = 7200,
    today: Any = None,
    manager: WebSessionManager | None = None,
) -> FastAPI:
    manager = manager or WebSessionManager(
        config, db_path=db_path, client=client, ttl_seconds=ttl_seconds, today=today
    )
    resolved_db = Path(db_path) if db_path else config.db_path
    # 启动时先建表/灌种子，避免第一个会话创建时并发初始化，也让 /health 如实反映 DB 状态。
    probe = prepare_database(config, resolved_db)
    probe.close()

    @asynccontextmanager
    async def lifespan(app: FastAPI):  # noqa: ANN202
        yield
        app.state.manager.close_all()

    app = FastAPI(title="StudyAgent", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.manager = manager
    app.state.config = config
    app.state.tools = _registry_tools()
    app.state.db_path = Path(db_path) if db_path else config.db_path

    # --- 中间件：请求体上限 + 安全头 ---------------------------------
    @app.middleware("http")
    async def _guard(request: Request, call_next):  # noqa: ANN001
        if request.method in {"POST", "PUT", "PATCH"}:
            length = request.headers.get("content-length")
            if length is not None:
                try:
                    if int(length) > _MAX_BODY_BYTES:
                        return JSONResponse(
                            status_code=400,
                            content=error_envelope("E_VALIDATION", "请求体不能超过 8 KB"),
                        )
                except ValueError:
                    pass
        response = await call_next(request)
        for key, value in SECURITY_HEADERS.items():
            response.headers.setdefault(key, value)
        return response

    # --- 异常统一转封套 ---------------------------------------------
    @app.exception_handler(AppError)
    async def _handle_app_error(_: Request, exc: AppError) -> JSONResponse:  # noqa: ANN001
        return JSONResponse(
            status_code=exc.status,
            content=error_envelope(exc.code, exc.message, field=exc.field),
        )

    @app.exception_handler(GateError)
    async def _handle_gate_error(_: Request, exc: GateError) -> JSONResponse:  # noqa: ANN001
        code = exc.code
        status = 404 if code == "E_PLAN_NOT_FOUND" else 409
        return JSONResponse(
            status_code=status,
            content=error_envelope(code, exc.message, field=exc.field),
        )

    @app.exception_handler(RequestValidationError)
    async def _handle_validation(_: Request, exc: RequestValidationError) -> JSONResponse:  # noqa: ANN001
        field = None
        message = "输入不合法"
        errors = exc.errors()
        if errors:
            loc = errors[0].get("loc") or ()
            field = str(loc[-1]) if loc else None
            message = str(errors[0].get("msg") or message)
        return JSONResponse(
            status_code=400,
            content=error_envelope("E_VALIDATION", message, field=field),
        )

    @app.exception_handler(Exception)
    async def _handle_internal(_: Request, exc: Exception) -> JSONResponse:  # noqa: ANN001
        log_event("error", code="E_INTERNAL", message=f"{exc.__class__.__name__}: {exc}")
        return JSONResponse(status_code=500, content=error_envelope("E_INTERNAL"))

    # --- 基础信息 ---------------------------------------------------
    @app.get("/api/health")
    def health() -> dict[str, Any]:
        started = time.perf_counter()
        db_state = "ok"
        try:
            if not app.state.db_path.exists():
                db_state = "missing"
        except Exception:
            db_state = "unknown"
        return ok_envelope(
            {
                "status": "ok",
                "model": config.model,
                "default_model": config.default_model,
                "offline": bool(config.offline),
                "db": db_state,
                "tools": len(app.state.tools),
                "today": (today or date.today()).isoformat(),
            },
            started=started,
        )

    @app.get("/api/tools")
    def tools() -> dict[str, Any]:
        started = time.perf_counter()
        return ok_envelope(
            {"tools": app.state.tools, "count": len(app.state.tools)}, started=started
        )

    @app.get("/api/models")
    def models() -> dict[str, Any]:
        started = time.perf_counter()
        items: list[dict[str, Any]] = []
        warning: str | None = None
        try:
            items = manager.list_models()
        except Exception as exc:
            warning = f"无法读取服务商模型列表：{exc.__class__.__name__}"
            log_event("model_list", ok=False, error=exc.__class__.__name__)
        if not items:
            items = [{"id": config.model, "owned_by": "configured"}]
            if warning is None:
                warning = "服务商没有返回模型，暂用当前配置模型"
        available = bool(not config.offline and warning is None and len(items) >= 1)
        return ok_envelope(
            {
                "models": items,
                "default": config.default_model,
                "current": config.model,
                "offline": bool(config.offline),
                "available": available,
                "warning": warning,
            },
            started=started,
        )

    # --- 历史（只读；不要求 X-Session-Id，服务重启后仍可浏览） ----------
    @app.get("/api/history")
    def history(limit: int = 8) -> dict[str, Any]:
        started = time.perf_counter()
        db = Database(app.state.db_path)
        try:
            sessions = history_repo.list_sessions(db, limit)
            overview = history_repo.overview(db)
        except Exception as exc:
            log_event("error", code="E_HISTORY", message=f"{exc.__class__.__name__}: {exc}")
            raise AppError("E_DB", "读取历史失败，请稍后重试") from exc
        finally:
            db.close()
        return ok_envelope(
            {
                "sessions": sessions,
                "recent_tasks": overview["recent_tasks"],
                "stats": overview["stats"],
            },
            started=started,
        )

    @app.get("/api/history/sessions/{history_id}")
    def history_session(history_id: str) -> dict[str, Any]:
        started = time.perf_counter()
        db = Database(app.state.db_path)
        try:
            detail = history_repo.get_session(db, history_id)
        except Exception as exc:
            log_event("error", code="E_HISTORY", message=f"{exc.__class__.__name__}: {exc}")
            raise AppError("E_DB", "读取历史失败，请稍后重试") from exc
        finally:
            db.close()
        if detail is None:
            raise AppError("E_SESSION_NOT_FOUND", "这条历史会话不存在或已清理")
        return ok_envelope(detail, started=started)

    # --- 学习概览详情（只读） ----------------------------------------
    @app.get("/api/overview/tasks")
    def overview_tasks(status: str = "open") -> dict[str, Any]:
        started = time.perf_counter()
        if status not in {"open", "done"}:
            raise AppError("E_VALIDATION", "status 只能是 open 或 done", field="status")
        db = Database(app.state.db_path)
        try:
            rows: list[dict[str, Any]] = []
            if status == "open":
                rows.extend(query_tasks(db, status="todo")["tasks"])
                rows.extend(query_tasks(db, status="doing")["tasks"])
                rows = sort_tasks(rows)
            else:
                rows = query_tasks(db, status="done")["tasks"]
        except Exception as exc:
            log_event("error", code="E_OVERVIEW", message=f"{exc.__class__.__name__}: {exc}")
            raise AppError("E_DB", "读取学习概览失败，请稍后重试") from exc
        finally:
            db.close()
        return ok_envelope(
            {"items": rows, "count": len(rows), "status": status}, started=started
        )

    @app.get("/api/overview/assignments")
    def overview_assignments() -> dict[str, Any]:
        started = time.perf_counter()
        db = Database(app.state.db_path)
        try:
            result = query_assignments(db, today=date.today())
        except Exception as exc:
            log_event("error", code="E_OVERVIEW", message=f"{exc.__class__.__name__}: {exc}")
            raise AppError("E_DB", "读取课程作业失败，请稍后重试") from exc
        finally:
            db.close()
        return ok_envelope(
            {
                "items": result["assignments"],
                "count": result["count"],
                "status": "assignments",
            },
            started=started,
        )

    # --- 会话 -------------------------------------------------------
    @app.post("/api/sessions")
    def create_session() -> JSONResponse:
        started = time.perf_counter()
        session = manager.create()
        payload = ok_envelope(session.session_view(), started=started)
        return JSONResponse(status_code=201, content=payload)

    @app.get("/api/sessions/{sid}")
    def get_session(sid: str, request: Request) -> dict[str, Any]:
        started = time.perf_counter()
        session = _require_session(request, sid)
        return ok_envelope(session.session_view(), started=started)

    @app.post("/api/sessions/{sid}/model")
    def set_model(sid: str, body: ModelRequest, request: Request) -> dict[str, Any]:
        started = time.perf_counter()
        session = _require_session(request, sid)
        target = body.model.strip()
        if session.turn_lock.locked():
            raise AppError("E_BUSY")
        try:
            items = manager.list_models()
            allowed = {
                str(item.get("id"))
                for item in items
                if isinstance(item, dict) and item.get("id")
            }
        except Exception:
            allowed = None
        current = getattr(session.loop.client, "name", config.model)
        if config.offline and target != current:
            raise AppError("E_MODEL", "离线模式不支持切换模型", field="model")
        if allowed is not None:
            if target not in allowed:
                raise AppError("E_MODEL", f"模型不在服务商列表中：{target}", field="model")
        elif target != current:
            raise AppError(
                "E_MODEL", "暂时无法读取服务商模型列表，不能切换模型", field="model"
            )
        try:
            name = session.set_model(target)
        except ModelError as exc:
            raise AppError("E_MODEL", str(exc), field="model") from exc
        return ok_envelope({"session_id": sid, "model": name}, started=started)

    @app.get("/api/sessions/{sid}/state")
    def get_state(sid: str, request: Request) -> dict[str, Any]:
        started = time.perf_counter()
        session = _require_session(request, sid)
        return ok_envelope(session.runtime_state(), started=started)

    @app.post("/api/sessions/{sid}/messages")
    def post_message(sid: str, body: MessageRequest, request: Request) -> dict[str, Any]:
        started = time.perf_counter()
        session = _require_session(request, sid)
        turn = session.run_message(body.text)
        return ok_envelope(turn, started=started)

    @app.post("/api/sessions/{sid}/plans/{plan_id}/confirm")
    def confirm_plan(
        sid: str, plan_id: str, request: Request, body: ConfirmRequest | None = None
    ) -> dict[str, Any]:
        started = time.perf_counter()
        session = _require_session(request, sid)
        turn = session.confirm(plan_id, body.plan_hash if body else None)
        return ok_envelope(turn, started=started)

    @app.post("/api/sessions/{sid}/plans/{plan_id}/reject")
    def reject_plan(
        sid: str, plan_id: str, request: Request, body: RejectRequest | None = None
    ) -> dict[str, Any]:
        started = time.perf_counter()
        session = _require_session(request, sid)
        plan = session.reject_plan(plan_id, body.reason if body else None)
        return ok_envelope(plan, started=started)

    @app.post("/api/sessions/{sid}/reset")
    def reset_session(sid: str, request: Request) -> dict[str, Any]:
        started = time.perf_counter()
        _require_session(request, sid)
        session = manager.reset(sid)
        return ok_envelope(session.session_view(), started=started)

    @app.delete("/api/sessions/{sid}")
    def delete_session(sid: str, request: Request) -> Response:
        _require_session(request, sid)
        manager.delete(sid)
        return Response(status_code=204)

    # --- 静态资源 ---------------------------------------------------
    app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(_INDEX_FILE)

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon() -> Response:
        return Response(status_code=204)

    return app