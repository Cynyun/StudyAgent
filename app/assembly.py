"""M111 纯装配：把配置、数据库、工具、模型与 AgentLoop 接起来。

CLI（M110）、Web（M145）与评估脚本共用这里的函数；本模块不含任何界面逻辑，
也不 import app.web，保证 CLI 用户无需安装 FastAPI。
"""
from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

from agent.capabilities import CapabilityStore
from agent.llm_client import build_client
from agent.loop import AgentLoop
from app.config import Config
from observability.logger import configure
from repositories.db import Database
from safety.confirmation import ConfirmGate
from safety.policy import Policy
from tools.assignments import SPEC as ASSIGNMENTS_SPEC
from tools.create_assignment import SPEC as CREATE_ASSIGNMENT_SPEC
from tools.create_task import SPEC as CREATE_TASK_SPEC
from tools.delete_assignment import SPEC as DELETE_ASSIGNMENT_SPEC
from tools.delete_task import SPEC as DELETE_TASK_SPEC
from tools.materials import SPEC as MATERIALS_SPEC
from tools.plan import SPEC as PLAN_SPEC
from tools.registry import ToolRegistry
from tools.tasks import SPEC as TASKS_SPEC
from tools.update_assignment import SPEC as UPDATE_ASSIGNMENT_SPEC
from tools.update_task import SPEC as UPDATE_TASK_SPEC


def build_registry(policy: Policy | None = None) -> ToolRegistry:
    registry = ToolRegistry(policy or Policy())
    for spec in (
        ASSIGNMENTS_SPEC,
        CREATE_ASSIGNMENT_SPEC,
        UPDATE_ASSIGNMENT_SPEC,
        DELETE_ASSIGNMENT_SPEC,
        TASKS_SPEC,
        CREATE_TASK_SPEC,
        UPDATE_TASK_SPEC,
        DELETE_TASK_SPEC,
        PLAN_SPEC,
        MATERIALS_SPEC,
    ):
        registry.register(spec)
    return registry


def prepare_database(
    config: Config, db_path: Path | None = None, reset: bool = False
) -> Database:
    path = Path(db_path) if db_path else config.db_path
    path.parent.mkdir(parents=True, exist_ok=True)
    db = Database(path)
    db.init_schema(config.schema_path)
    # 旧库兼容：软删除列是后加的，CREATE TABLE IF NOT EXISTS 不会自动补
    db.ensure_column("assignments", "updated_at", "TEXT")
    db.ensure_column("assignments", "archived_at", "TEXT")
    db.ensure_column("tasks", "archived_at", "TEXT")
    try:
        db.init_rag_schema(config.rag_schema_path)
    except Exception:
        # RAG 表是增强能力；缺失/损坏不阻断业务工具
        pass
    if reset:
        db.reset()
    if db.table_count("assignments") == 0:
        db.execute_script(config.seed_path)
    return db


def build_loop(
    config: Config,
    *,
    db_path: Path | None = None,
    today: date | None = None,
    reset: bool = False,
    client: Any = None,
    on_tool_event: Any = None,
    on_model_event: Any = None,
) -> tuple[AgentLoop, Database]:
    db = prepare_database(config, db_path, reset=reset)
    config.log_path.parent.mkdir(parents=True, exist_ok=True)
    configure(config.log_path, echo=config.echo_log)
    gate = ConfirmGate(ttl_seconds=config.confirm_ttl_seconds)
    registry = build_registry()
    llm = client or build_client(config)
    capabilities = CapabilityStore(
        config.capabilities_path,
        client=llm,
        base_url=config.base_url,
        model=getattr(llm, "name", config.model),
        offline=config.offline,
    )
    loop = AgentLoop(
        registry,
        llm,
        db,
        gate,
        today=today or date.today(),
        max_steps=config.max_steps,
        on_tool_event=on_tool_event,
        on_model_event=on_model_event,
        capabilities=capabilities,
    )
    loop.ctx.traces["materials_dir"] = str(config.materials_dir)
    loop.ctx.traces["rag"] = config.rag_settings()
    return loop, db