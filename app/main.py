"""M110 应用入口：CLI / 演示 / 离线 / Web 四种运行方式。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.assembly import build_loop, build_registry, prepare_database
from app.cli import print_model_event, print_tool_event, run_repl
from app.config import load_config

# 保留旧的 re-export：tests/conftest.py、scripts/run_eval.py 等仍从这里 import。
__all__ = ["build_loop", "build_registry", "prepare_database", "main"]


DEMO_TURNS = (
    "我下周有三门课的作业，帮我看看截止日期",
    "结合我每天能学习 2 小时，帮我制定一份学习计划",
    "好的，按你的来",
    "确认",
)


def run_demo(loop: Any) -> int:
    print("=== 离线演示（规则客户端 + 真实 SQLite 写入）===")
    for text in DEMO_TURNS:
        print(f"\n你> {text}")
        reply = loop.run_turn(text)
        print(f"助理> {reply}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="StudyAgent 学习助理")
    parser.add_argument("--model", default=None, help="模型名，默认取 STUDYAGENT_MODEL / STUDYAGENT_DEFAULT_MODEL")
    parser.add_argument("--offline", action="store_true", help="使用离线规则客户端")
    parser.add_argument("--demo", action="store_true", help="跑一段固定的离线演示")
    parser.add_argument("--once", default=None, help="只处理一句用户输入后退出")
    parser.add_argument("--db", default=None, help="数据库路径")
    parser.add_argument("--reset", action="store_true", help="清空业务数据后重新灌种子")
    parser.add_argument("--init-only", action="store_true", help="只初始化数据库")
    parser.add_argument("--web", action="store_true", help="启动本地 Web 界面")
    parser.add_argument("--host", default="127.0.0.1", help="Web 监听地址，默认 127.0.0.1")
    parser.add_argument("--port", type=int, default=8000, help="Web 端口，默认 8000")
    parser.add_argument("--no-open", action="store_true", help="启动后不自动打开浏览器")
    args = parser.parse_args(argv)

    config = load_config(offline=True if (args.offline or args.demo) else None, model=args.model)
    db_path = Path(args.db) if args.db else None

    if args.init_only:
        db = prepare_database(config, db_path, reset=args.reset)
        print(f"数据库就绪：{db.path}")
        db.close()
        return 0

    if args.web:
        # 延迟 import：CLI 用户不装 FastAPI 也能用
        from app.web.bootstrap import run_web

        return run_web(
            config,
            host=args.host,
            port=args.port,
            db_path=db_path,
            open_browser=not args.no_open,
        )

    loop, db = build_loop(
        config,
        db_path=db_path,
        reset=args.reset,
        on_tool_event=None if args.demo else print_tool_event,
        on_model_event=None if (args.demo or args.offline) else print_model_event,
    )
    try:
        if args.demo:
            return run_demo(loop)
        if args.once:
            print(loop.run_turn(args.once))
            return 0
        return run_repl(loop, config.log_path, config)
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())