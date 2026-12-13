"""附件缓存、提取、限额、能力探测与 Web 上传契约。"""
from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agent.attachments import AttachmentInput, build_user_content
from agent.llm_client import ScriptedClient
from agent.loop import AgentLoop
from agent.capabilities import (
    FUNCTION_CALLING,
    IMAGE,
    CapabilityError,
    CapabilityStore,
    model_key,
)
from app.config import load_config
from app.web.server import create_app
from services.attachment_service import (
    AttachmentError,
    LARGE_TEXT_CHARS,
    resolve_for_send,
    store_upload,
)

PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c6360000000020001e221bc330000000049454e44ae426082"
)


def _docx_bytes() -> bytes:
    from docx import Document

    doc = Document()
    doc.add_paragraph("第三章 导数")
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "概念"
    table.cell(0, 1).text = "极限"
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_text_attachment_cached_and_full_text(db, tmp_path):
    data = ("第一段" * 600).encode("utf-8")
    first = store_upload(db, tmp_path / "att", "s1", "notes.txt", data)
    assert first["kind"] == "text"
    assert first["char_count"] == 1800
    assert first["requires_confirmation"] is True
    second = store_upload(db, tmp_path / "att", "s2", "改名.txt", data)
    assert second["attachment_id"] != first["attachment_id"]
    assert second["cached"] is True
    assert second["char_count"] == 1800
    rows = db.query("SELECT COUNT(*) AS n FROM attachment_files")
    assert rows[0]["n"] == 1

    with pytest.raises(AttachmentError) as exc:
        resolve_for_send(
            db, tmp_path / "att", "s1", [first["attachment_id"]], ack_ids=[]
        )
    assert exc.value.code == "E_ATTACHMENT_CONFIRM"

    inputs = resolve_for_send(
        db,
        tmp_path / "att",
        "s1",
        [first["attachment_id"]],
        ack_ids=[first["attachment_id"]],
    )
    assert inputs[0].text == "第一段" * 600
    assert len(inputs[0].text) == 1800


def test_docx_image_and_invalid_type(db, tmp_path):
    docx = store_upload(db, tmp_path / "att", "s", "第三章.docx", _docx_bytes())
    assert docx["kind"] == "docx"
    assert docx["char_count"] > 0
    extracted = db.query_one(
        "SELECT extracted_path FROM attachment_files WHERE kind = 'docx'"
    )
    text = (tmp_path / "att" / extracted["extracted_path"]).read_text(encoding="utf-8")
    assert "第三章 导数" in text
    assert "概念: 极限" in text

    image = store_upload(db, tmp_path / "att", "s", "图.png", PNG)
    assert image["kind"] == "image"
    assert image["char_count"] == 0
    assert image["requires_confirmation"] is False

    with pytest.raises(AttachmentError) as exc:
        store_upload(db, tmp_path / "att", "s", "fake.png", b"not a png")
    assert exc.value.code == "E_ATTACHMENT_TYPE"
    with pytest.raises(AttachmentError) as exc:
        store_upload(db, tmp_path / "att", "s", "evil.html", b"<script>")
    assert exc.value.code == "E_ATTACHMENT_TYPE"


def test_attachment_limits(db, tmp_path):
    text_ids = []
    for index in range(6):
        view = store_upload(
            db, tmp_path / "att", "limit", f"t{index}.txt", f"内容 {index}".encode()
        )
        text_ids.append(view["attachment_id"])
    with pytest.raises(AttachmentError) as exc:
        resolve_for_send(db, tmp_path / "att", "limit", text_ids)
    assert exc.value.code == "E_ATTACHMENT_LIMIT"

    image_ids = []
    for index in range(11):
        data = PNG + bytes([index])
        view = store_upload(db, tmp_path / "att", "images", f"{index}.png", data)
        image_ids.append(view["attachment_id"])
    with pytest.raises(AttachmentError) as exc:
        resolve_for_send(db, tmp_path / "att", "images", image_ids)
    assert exc.value.code == "E_ATTACHMENT_LIMIT"


def test_wrap_attachment_does_not_truncate():
    body = "资料" * 5000
    content = build_user_content(
        "总结",
        [
            AttachmentInput(
                attachment_id="a1",
                filename="a.txt",
                kind="text",
                mime="text/plain",
                text=body,
                char_count=len(body),
            )
        ],
    )
    assert isinstance(content, str)
    assert body in content
    assert "truncated" not in content
    assert '<data source="attachment:a.txt">' in content

    image_content = build_user_content(
        "看图",
        [
            AttachmentInput(
                attachment_id="a2",
                filename="x.png",
                kind="image",
                mime="image/png",
                image_data_url="data:image/png;base64,AAAA",
            )
        ],
    )
    assert isinstance(image_content, list)
    assert image_content[0]["type"] == "text"
    assert image_content[1]["type"] == "image_url"


def test_agent_receives_attachment_content(db, gate, registry):
    loop = AgentLoop(registry, ScriptedClient([{"content": "已阅读"}]), db, gate)
    reply = loop.run_turn(
        "总结附件",
        attachments=[
            AttachmentInput(
                attachment_id="a",
                filename="notes.txt",
                kind="text",
                mime="text/plain",
                text="完整资料" * 500,
                char_count=2000,
            )
        ],
    )
    assert reply == "已阅读"
    content = loop.conv.messages[-2]["content"]
    assert isinstance(content, str)
    assert "完整资料" * 500 in content
    assert "<data" in content


class _ProbeClient:
    name = "probe-model"
    base_url = "http://example.invalid/v1"

    def __init__(self, result):
        self.result = result

    def probe_capability(self, capability):
        return self.result


def test_capability_probe_persists_and_invalidates(tmp_path):
    path = tmp_path / "caps.json"
    client = _ProbeClient(("supported", "ok"))
    store = CapabilityStore(path, client=client, base_url=client.base_url, model=client.name)
    assert store.ensure(IMAGE) is True
    assert store.ensure(FUNCTION_CALLING) is True
    data = json.loads(path.read_text(encoding="utf-8"))
    key = model_key(client.base_url, client.name)
    assert data["models"][key]["modalities"]["image"] is True
    assert data["models"][key]["function_calling"] is True

    store.note_failure(IMAGE, "image input is not supported by this model")
    assert store.snapshot()["modalities"]["image"] is False

    unsupported = CapabilityStore(
        tmp_path / "u.json",
        client=_ProbeClient(("unsupported", "no vision")),
        base_url=client.base_url,
        model="u",
    )
    with pytest.raises(CapabilityError) as exc:
        unsupported.ensure(IMAGE)
    assert exc.value.code == "E_CAPABILITY_UNSUPPORTED"

    unknown = CapabilityStore(
        tmp_path / "x.json",
        client=_ProbeClient(("unknown", "timeout")),
        base_url=client.base_url,
        model="x",
    )
    with pytest.raises(CapabilityError) as exc:
        unknown.ensure(IMAGE)
    assert exc.value.code == "E_CAPABILITY_UNKNOWN"
    assert unknown.snapshot()["status"] == "degraded"


def test_web_upload_confirm_preview_and_image_capability(tmp_path):
    config = load_config(offline=True)
    config.db_path = tmp_path / "web.db"
    config.log_path = tmp_path / "run.jsonl"
    config.attachments_dir = tmp_path / "attachments"
    config.capabilities_path = tmp_path / "caps.json"
    app = create_app(config, db_path=config.db_path)
    with TestClient(app) as client:
        sid = client.post("/api/sessions").json()["data"]["session_id"]
        headers = {"X-Session-Id": sid}
        upload = client.post(
            f"/api/sessions/{sid}/attachments",
            headers=headers,
            files={"file": ("long.txt", ("字" * (LARGE_TEXT_CHARS + 8)).encode(), "text/plain")},
        )
        assert upload.status_code == 200, upload.text
        item = upload.json()["data"]
        assert item["requires_confirmation"] is True
        assert item["sendable"] is True

        rejected = client.post(
            f"/api/sessions/{sid}/messages",
            headers=headers,
            json={"text": "总结", "attachment_ids": [item["attachment_id"]]},
        )
        assert rejected.status_code == 409
        assert rejected.json()["error"]["code"] == "E_ATTACHMENT_CONFIRM"

        accepted = client.post(
            f"/api/sessions/{sid}/messages",
            headers=headers,
            json={
                "text": "总结",
                "attachment_ids": [item["attachment_id"]],
                "large_text_ack_ids": [item["attachment_id"]],
            },
        )
        assert accepted.status_code == 200, accepted.text

        # 预览允许用当前 session token（<img> 不能自定义头）
        preview = client.get(item["preview_url"])
        assert preview.status_code == 200
        assert "字" in preview.text

        image = client.post(
            f"/api/sessions/{sid}/attachments",
            headers=headers,
            files={"file": ("pic.png", PNG, "image/png")},
        )
        assert image.status_code == 200, image.text
        image_item = image.json()["data"]
        assert image_item["kind"] == "image"
        assert image_item["sendable"] is False
        assert "图片" in (image_item["capability_message"] or "")
        assert client.get(image_item["preview_url"]).status_code == 200

        removed = client.delete(
            f"/api/sessions/{sid}/attachments/{image_item['attachment_id']}",
            headers=headers,
        )
        assert removed.status_code == 200
        missing = client.get(
            f"/api/sessions/{sid}/attachments/{image_item['attachment_id']}/preview?token={sid}"
        )
        assert missing.status_code == 404
