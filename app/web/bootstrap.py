"""M145 Web 启动：读取配置、创建应用、启动 uvicorn。

--web 分支才 import 本模块，CLI 用户不需要安装 FastAPI。
"""
from __future__ import annotations

import threading
import time
import webbrowser
from pathlib import Path
from typing import Any

from app.config import Config
from app.web.server import create_app


def _open_later(url: str, delay: float = 1.2) -> None:
    def _run() -> None:
        time.sleep(delay)
        try:
            webbrowser.open(url)
        except Exception:
            pass

    threading.Thread(target=_run, daemon=True).start()


def _start_cleanup(app: Any, interval: float = 60.0) -> None:
    manager = app.state.manager

    def _run() -> None:
        while True:
            time.sleep(interval)
            try:
                manager.cleanup()
            except Exception:
                pass

    threading.Thread(target=_run, daemon=True).start()


def run_web(
    config: Config,
    *,
    host: str = "127.0.0.1",
    port: int = 8000,
    db_path: Path | None = None,
    open_browser: bool = False,
) -> int:
    import uvicorn

    from agent.llm_client import ModelError, build_client

    try:
        # 只做启动前配置校验；不要把这个 client 传给会话池，
        # 否则切换模型会改到所有会话共享的同一个实例。
        build_client(config)
    except ModelError as exc:
        print(f"无法启动 Web：{exc}")
        print("提示：可以加 --offline 使用离线规则模型启动演示界面。")
        return 2

    app = create_app(config, db_path=db_path)
    _start_cleanup(app)

    if host not in {"127.0.0.1", "localhost", "::1"}:
        print("*" * 72)
        print("警告：当前 Web 界面没有登录，绑定到非本机地址可能被同网段访问。")
        print("      仅建议在课程演示时临时使用，演示结束请关闭进程。")
        print("*" * 72)

    url = f"http://{'127.0.0.1' if host in {'0.0.0.0', '::'} else host}:{port}/"
    mode = "离线规则模型" if config.offline else f"模型 {config.model}"
    print(f"StudyAgent Web 已启动：{url}（{mode}）")
    print("按 Ctrl+C 停止。")

    if open_browser:
        _open_later(url)

    uvicorn.run(app, host=host, port=port, log_level="info")
    return 0