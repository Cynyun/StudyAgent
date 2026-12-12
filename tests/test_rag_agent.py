"""M210/M620：资料声称必须来自本轮检索，<data> 只当数据。"""
from __future__ import annotations

from pathlib import Path

from agent.llm_client import LLMReply
from agent.prompts import UNVERIFIED_MATERIAL_REPLY
from app.config import load_config
from app.main import build_loop


class _HallucinatingClient:
    name = "fake"

    def chat(self, messages, tools=None):  # noqa: ANN001
        return LLMReply(content="资料中写了 TCP 必须四次握手才能建立连接。")


def test_material_claim_without_retrieval_is_replaced(tmp_path: Path) -> None:
    config = load_config(offline=True)
    loop, db = build_loop(
        config, db_path=tmp_path / "study.db", client=_HallucinatingClient()
    )
    try:
        reply = loop.run_turn("资料里 TCP 为什么需要三次握手？")
        assert reply == UNVERIFIED_MATERIAL_REPLY
        assert loop.ctx.traces.get("claimed") == 1
    finally:
        db.close()
