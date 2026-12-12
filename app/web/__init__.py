"""Web 表现层（M141–M145）：FastAPI 路由、会话、DTO 与静态前端。"""
from __future__ import annotations

__all__ = ["create_app", "run_web"]


def __getattr__(name: str):
    if name == "create_app":
        from app.web.server import create_app

        return create_app
    if name == "run_web":
        from app.web.bootstrap import run_web

        return run_web
    raise AttributeError(name)