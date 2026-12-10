"""M110 应用装配与入口：把各层接起来，提供 CLI / 演示 / 离线三种运行方式。"""
from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.llm_client import build_client
from agent.loop import AgentLoop
from app.cli import run_repl
from app.config import Config, load_config
from observability.logger import configure
from repositories.db import Database
from safety.confirmation import ConfirmGate
from safety.policy import Policy
from tools.assignments import SPEC as ASSIGNMENTS_SPEC
from tools.create_task import SPEC as CREATE_TASK_SPEC
from tools.materials import SPEC as MATERIALS_SPEC
from tools.plan import SPEC as PLAN_SPEC
from tools.registry import ToolRegistry
from tools.tasks import SPEC as TASKS_SPEC


def build_registry(policy: Policy | None = None) -> ToolRegistry:
    registry = ToolRegistry(policy or Policy())
    for spec in (
        ASSIGNMENTS_SPEC,
        TASKS_SPEC,
        PLAN_SPEC,
        CREATE_TASK_SPEC,
        MATERIALS_SPEC,
    ):
        registry.register(spec)
    return registry


def prepare_database(config: Config, db_path: Path | None = None, reset: bool = False) -> Database:
    path = Path(db_path) if db_path else config.db_path
    path.parent.mkdir(parents=True, exist_ok=True)
    db = Database(path)
    db.init_schema(config.schema_path)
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
) -> tuple[AgentLoop, Database]:
    db = prepare_database(config, db_path, reset=reset)
    config.log_path.parent.mkdir(parents=True, exist_ok=True)
    configure(config.log_path, echo=config.echo_log)
    gate = ConfirmGate(ttl_seconds=config.confirm_ttl_seconds)
    registry = build_registry()
    llm = client or build_client(config)
    loop = AgentLoop(
        registry, llm, db, gate, today=today or date.today(), max_steps=config.max_steps
    )
    loop.ctx.traces["materials_dir"] = str(config.project_root / "materials")
    return loop, db


DEMO_TURNS = (
    "我下周有三门课的作业，帮我看看截止日期",
    "结合我每天能学习 2 小时，帮我制定一份学习计划",
    "好的，按你的来",
    "确认",
)


def run_demo(loop: AgentLoop) -> int:
    print("=== 离线演示（规则客户端 + 真实 SQLite 写入）===")
    for text in DEMO_TURNS:
        print(f"\n你> {text}")
        reply = loop.run_turn(text)
        print(f"助理> {reply}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="StudyAgent 学习助理")
    parser.add_argument("--model", default=None, help="模型名，默认取 STUDYAGENT_MODEL")
    parser.add_argument("--offline", action="store_true", help="使用离线规则客户端")
    parser.add_argument("--demo", action="store_true", help="跑一段固定的离线演示")
    parser.add_argument("--once", default=None, help="只处理一句用户输入后退出")
    parser.add_argument("--db", default=None, help="数据库路径")
    parser.add_argument("--reset", action="store_true", help="清空业务数据后重新灌种子")
    parser.add_argument("--init-only", action="store_true", help="只初始化数据库")
    args = parser.parse_args(argv)

    config = load_config(offline=True if (args.offline or args.demo) else None, model=args.model)
    db_path = Path(args.db) if args.db else None

    if args.init_only:
        db = prepare_database(config, db_path, reset=args.reset)
        print(f"数据库就绪：{db.path}")
        db.close()
        return 0

    loop, db = build_loop(config, db_path=db_path, reset=args.reset)
    try:
        if args.demo:
            return run_demo(loop)
        if args.once:
            print(loop.run_turn(args.once))
            return 0
        return run_repl(loop, config.log_path)
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
