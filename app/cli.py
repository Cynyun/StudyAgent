"""M130 命令行聊天界面：多轮对话、确认、退出命令。"""
from __future__ import annotations

import sys
from typing import Any

HELP = """可用命令：
  /help   显示帮助
  /reset  清空对话上下文（不清数据库）
  /log    显示最近 5 条事件日志
  /quit   退出"""


def run_repl(loop: Any, log_path: Any = None) -> int:
    print("StudyAgent 学习助理（输入 /help 查看命令，/quit 退出）")
    print(f"今天：{loop.today.isoformat()}；日志：{log_path}")
    while True:
        try:
            text = input("\n你> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n再见。")
            return 0
        if not text:
            continue
        if text in {"/quit", "/exit", "quit", "exit"}:
            print("再见。")
            return 0
        if text == "/help":
            print(HELP)
            continue
        if text == "/reset":
            loop.conv.reset_window()
            print("（上下文已清空）")
            continue
        if text == "/log":
            _print_log(log_path)
            continue
        reply = loop.run_turn(text)
        print(f"\n助理> {reply}")


def _print_log(log_path: Any, limit: int = 5) -> None:
    import json
    from pathlib import Path

    path = Path(log_path) if log_path else None
    if path is None or not path.exists():
        print("（暂无日志）")
        return
    lines = path.read_text(encoding="utf-8").splitlines()[-limit:]
    for line in lines:
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        print(f"  {record.get('ts')} {record.get('event')} {record.get('tool') or ''}")
