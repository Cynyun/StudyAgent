"""M130 命令行聊天界面：多轮对话、确认、退出命令。"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

from agent.capabilities import IMAGE, CapabilityError
from services.attachment_service import (
    LARGE_TEXT_CHARS,
    MAX_IMAGE_ATTACHMENTS,
    MAX_TEXT_ATTACHMENTS,
    AttachmentError,
    resolve_for_send,
    store_upload,
)

HELP = """可用命令：
  /help   显示帮助
  /tools  列出当前注册的工具
  /model  列出服务商模型；/model <id> 切换当前模型
  /attach <path>  添加附件到下一次提问
  /attachments    查看已附加文件
  /clear-attachments  清空待发送附件
  /caps   查看当前模型能力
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


def run_repl(loop: Any, log_path: Any = None, config: Any = None) -> int:
    staged: list[dict[str, Any]] = []
    ack_ids: set[str] = set()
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
        if text == "/attachments":
            _print_attachments(staged)
            continue
        if text == "/attach" or text.startswith("/attach "):
            _handle_attach(loop, config, staged, ack_ids, text)
            continue
        if text == "/clear-attachments":
            staged.clear()
            ack_ids.clear()
            print("（待发送附件已清空；缓存文件仍保留）")
            continue
        if text == "/caps":
            _print_capabilities(loop)
            continue
        if text == "/reset":
            loop.conv.reset_window()
            staged.clear()
            ack_ids.clear()
            print("（上下文已清空）")
            continue
        if text == "/log":
            _print_log(log_path)
            continue
        try:
            attachments = _resolve_staged(loop, config, staged, ack_ids)
            reply = loop.run_turn(text, attachments=attachments)
        except (AttachmentError, CapabilityError) as exc:
            print(f"\n！（{getattr(exc, 'code', 'E_ATTACHMENT')}）{exc.message}")
            continue
        staged.clear()
        ack_ids.clear()
        print(f"\n助理> {reply}")


def _handle_attach(
    loop: Any,
    config: Any,
    staged: list[dict[str, Any]],
    ack_ids: set[str],
    command: str,
) -> None:
    if config is None:
        print("当前入口没有附件存储配置，无法添加附件")
        return
    parts = command.split(maxsplit=1)
    if len(parts) == 1 or not parts[1].strip():
        print("用法：/attach <文件路径>")
        return
    raw = parts[1].strip().strip('"').strip("'")
    path = Path(raw)
    if not path.exists() or not path.is_file():
        print(f"文件不存在：{path}")
        return
    text_count = sum(1 for item in staged if item.get("kind") != "image")
    image_count = sum(1 for item in staged if item.get("kind") == "image")
    try:
        data = path.read_bytes()
        view = store_upload(
            loop.ctx.db, config.attachments_dir, "cli", path.name, data
        )
    except AttachmentError as exc:
        print(f"添加失败：{exc.message}")
        return
    except OSError as exc:
        print(f"读取文件失败：{exc}")
        return

    kind = view.get("kind")
    if kind == "image":
        if image_count >= MAX_IMAGE_ATTACHMENTS:
            print(f"单条消息最多 {MAX_IMAGE_ATTACHMENTS} 张图片")
            return
        try:
            loop.check_image_capability()
        except CapabilityError as exc:
            print(f"已保存图片，但不会加入本轮：{exc.message}")
            return
        print(f"已添加图片：{view['filename']}（{view['size']} 字节，将按多模态发送）")
    else:
        if text_count >= MAX_TEXT_ATTACHMENTS:
            print(f"单条消息最多 {MAX_TEXT_ATTACHMENTS} 个文本附件")
            return
        message = (
            f"已提取 {view['char_count']} 字"
            + (f"，共 {view['page_count']} 页" if view.get("page_count") else "")
        )
        print(f"已添加附件：{view['filename']}（{message}）")
        if view.get("requires_confirmation"):
            answer = input(
                f"  该附件超过 {LARGE_TEXT_CHARS} 字，是否继续加入本轮上下文？[y/N] "
            ).strip().lower()
            if answer not in {"y", "yes"}:
                print("（已保存并缓存提取结果，但不会加入本轮消息）")
                return
            ack_ids.add(view["attachment_id"])
    staged.append(view)


def _print_attachments(staged: list[dict[str, Any]]) -> None:
    if not staged:
        print("（没有待发送附件）")
        return
    print("待发送附件：")
    for index, item in enumerate(staged, start=1):
        if item.get("kind") == "image":
            print(f"  {index}. [图片] {item.get('filename')}（{item.get('size')} 字节）")
        else:
            print(
                f"  {index}. {item.get('filename')}（{item.get('char_count')} 字"
                + (f"，{item.get('page_count')} 页" if item.get("page_count") else "")
                + "）"
            )


def _resolve_staged(
    loop: Any, config: Any, staged: list[dict[str, Any]], ack_ids: set[str]
) -> list[Any]:
    if not staged:
        return []
    return resolve_for_send(
        loop.ctx.db,
        config.attachments_dir,
        "cli",
        [item["attachment_id"] for item in staged],
        ack_ids=ack_ids,
    )


def _print_capabilities(loop: Any) -> None:
    store = getattr(loop, "capabilities", None)
    if store is None:
        print("（当前客户端没有能力表）")
        return
    item = store.snapshot()
    modalities = item.get("modalities") or {}
    print(f"模型：{item.get('model')}")
    print(f"  文本：{_cap_label(modalities.get('text'))}")
    print(f"  图片：{_cap_label(modalities.get('image'))}")
    print(f"  工具调用：{_cap_label(item.get('function_calling'))}")
    print(f"  来源：{item.get('source')}；状态：{item.get('status')}")
    print(f"  最近检查：{item.get('last_checked_at') or '—'}")
    if item.get("last_error"):
        print(f"  最近错误：{str(item['last_error'])[:200]}")


def _cap_label(value: Any) -> str:
    if value is True:
        return "支持"
    if value is False:
        return "不支持"
    return "未知"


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
