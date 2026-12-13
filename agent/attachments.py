"""M251 附件上下文：把文本/图片附件拼成模型可消费的 user content。

文本附件不截断（是否发送由外层按字符数确认），并统一包裹成不可信数据；
图片走 OpenAI 兼容的 image_url 多模态内容，不放进 tool result。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from safety.injection import wrap_untrusted

TEXT_KINDS = {"text", "pdf", "docx"}


@dataclass
class AttachmentInput:
    attachment_id: str
    filename: str
    kind: str
    mime: str
    text: str | None = None
    image_data_url: str | None = None
    char_count: int = 0
    page_count: int = 0

    @property
    def is_image(self) -> bool:
        return self.kind == "image"

    @property
    def is_text(self) -> bool:
        return self.kind in TEXT_KINDS


def _label(attachment: AttachmentInput, index: int) -> str:
    bits = [f"附件 {index}", attachment.filename]
    if attachment.is_image:
        bits.append("图片")
    else:
        bits.append(f"{attachment.char_count} 字")
    return " · ".join(bits)


def build_user_content(text: str, attachments: list[AttachmentInput] | None = None) -> str | list[dict[str, Any]]:
    """无附件返回 str，保持旧调用方与文本模型完全兼容。"""
    items = list(attachments or [])
    if not items:
        return text

    text_parts = [text or ""]
    image_parts: list[dict[str, Any]] = []
    for index, attachment in enumerate(items, start=1):
        if attachment.is_image:
            if attachment.image_data_url:
                image_parts.append(
                    {
                        "type": "image_url",
                        "image_url": {"url": attachment.image_data_url},
                    }
                )
            continue
        if not attachment.is_text:
            continue
        text_parts.append(f"\n\n[{_label(attachment, index)}]")
        text_parts.append(
            wrap_untrusted(
                attachment.text or "",
                f"attachment:{attachment.filename}",
                limit=None,
            )
        )

    combined = "\n".join(text_parts).strip()
    if not image_parts:
        return combined
    return [{"type": "text", "text": combined}, *image_parts]
