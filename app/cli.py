"""M130 命令行聊天界面：多轮对话、确认、退出命令。"""
from __future__ import annotations

import threading
import time
from typing import Any

HELP = """可用命令：
  /help   显示帮助
  /tools  列出当前注册的工具
  /model  列出服务商模型；/model <id> 切换当前模型
  /reset  清空对话上下文（不清数据库）
  /log    显示最近 5 条事件日志
  /quit   退出"""


class _ModelWait:
    """在模型思考期间显示秒级进度；终端不支持光标控制也不影响输出。"""

    def __init__(self) -> None:
        self._stop = threading.Event()
        self._started = time.monotonic()
        self._printed = False
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(1.0):
            elapsed = max(0, int(time.monotonic() - self._started))
            print(f"\r  … 正在等待模型响应（{elapsed}s）", end="", flush=True)
            self._printed = True

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=1.0)
        if self._printed:
            print("\r" + " " * 40 + "\r", end="", flush=True)


_MODEL_WAIT: _ModelWait | None = None


def print_model_event(phase: str, **fields: Any) -> None:
    global _MODEL_WAIT
    if phase == "start":
        _MODEL_WAIT = _ModelWait()
        _MODEL_WAIT.start()
        return
    if phase == "end" and _MODEL_WAIT is not None:
        wait, _MODEL_WAIT = _MODEL_WAIT, None
        wait.stop()


def print_tool_event(
    phase: str,
    name: str,
    *,
    ok: bool | None = None,
    elapsed_ms: float | None = None,
    error: str | None = None,
) -> None:
    if phase == "start":
        print(f"  → 正在调用 {name}…", flush=True)
        return
    seconds = (elapsed_ms or 0) / 1000
    if ok:
        print(f"  ✓ {name} 成功（{seconds:.2f}s）", flush=True)
    else:
        code = f"{error}，" if error else ""
        print(f"  ✗ {name} 失败（{code}{seconds:.2f}s）", flush=True)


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
        if text == "/tools":
            print(loop.registry.describe())
            continue
        if text == "/model" or text.startswith("/model "):
            _handle_model(loop, text)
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


def _handle_model(loop: Any, command: str) -> None:
    current = getattr(loop.client, "name", "?")
    lister = getattr(loop.client, "list_models", None)
    parts = command.split(maxsplit=1)
    if len(parts) == 1:
        if not callable(lister):
            print(f"当前离线/脚本客户端不支持模型列表；当前模型：{current}")
            return
        try:
            models = lister()
        except Exception as exc:
            print(f"读取模型列表失败：{exc}；当前模型：{current}")
            return
        if not models:
            print(f"服务商没有返回模型；当前模型：{current}")
            return
        print("服务商模型：")
        for item in models:
            model_id = item.get("id") if isinstance(item, dict) else str(item)
            print(f"  {'*' if model_id == current else ' '} {model_id}")
        print("用法：/model <model-id>")
        return

    target = parts[1].strip()
    if not target:
        print("用法：/model <model-id>")
        return
    if not callable(lister):
        print(f"当前离线/脚本客户端不支持切换模型；当前模型：{current}")
        return
    try:
        listed = {
            item.get("id") if isinstance(item, dict) else str(item)
            for item in lister()
        }
    except Exception:
        listed = set()
    if listed and target not in listed:
        print(f"模型不在服务商列表中：{target}")
        return
    try:
        loop.set_model(target)
    except Exception as exc:
        print(f"切换模型失败：{exc}")
        return
    print(f"已切换模型：{target}")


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
