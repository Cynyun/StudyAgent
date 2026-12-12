"""M441 嵌入客户端：OpenAI 兼容 /v1/embeddings，批量、重试、维度校验。

只依赖 openai 与标准库；被 M440（在线检索）与 M870（离线索引）复用，
保证入库与查询使用同一模型、同一维度。
"""
from __future__ import annotations

import time
from typing import Any, Sequence


class EmbeddingError(RuntimeError):
    """嵌入服务不可用或返回不合规。"""


def embed_texts(
    texts: Sequence[str],
    *,
    base_url: str,
    model: str,
    api_key: str,
    timeout: float,
    expected_dim: int,
    retries: int = 2,
    batch_size: int = 16,
) -> list[list[float]]:
    """把一批文本转成向量；失败抛 EmbeddingError，由调用方决定降级。"""
    items = [str(text or "") for text in texts]
    if not items:
        return []
    try:
        from openai import OpenAI
    except Exception as exc:  # pragma: no cover - 依赖缺失
        raise EmbeddingError(f"openai SDK 不可用：{exc}") from exc

    # 重试由本函数的 retries 控制；关闭 SDK 自带重试，避免超时被放大成数倍。
    client = OpenAI(api_key=api_key, base_url=base_url, timeout=timeout, max_retries=0)
    vectors: list[list[float]] = []
    for start in range(0, len(items), max(1, batch_size)):
        batch = items[start : start + max(1, batch_size)]
        last_error: Exception | None = None
        for attempt in range(retries + 1):
            try:
                response = client.embeddings.create(model=model, input=batch)
                rows = sorted(response.data, key=lambda row: getattr(row, "index", 0))
                if len(rows) != len(batch):
                    raise EmbeddingError(
                        f"嵌入返回数量不符：期望 {len(batch)}，实际 {len(rows)}"
                    )
                for row in rows:
                    vector = list(getattr(row, "embedding", []) or [])
                    if len(vector) != expected_dim:
                        raise EmbeddingError(
                            f"嵌入维度不符：期望 {expected_dim}，实际 {len(vector)}；"
                            "请检查 STUDYAGENT_EMBED_MODEL/DIM 或重建索引"
                        )
                    vectors.append([float(value) for value in vector])
                break
            except EmbeddingError:
                raise
            except Exception as exc:  # 网络/服务端错误
                last_error = exc
                if attempt < retries:
                    time.sleep(1.0 * (2**attempt))
        else:
            raise EmbeddingError(f"嵌入调用失败：{last_error}")
    return vectors


def embedding_config(settings: dict[str, Any] | None = None) -> dict[str, Any]:
    """从 M120 的 rag_settings() 取出嵌入参数。

    这里不再内置服务地址、模型或维度；缺失时直接报配置错误，
    由调用方决定降级（在线检索退 FTS5，离线索引提示先配置 .env）。
    """
    settings = settings or {}
    required = ("embed_base_url", "embed_model", "embed_dim", "embed_api_key", "embed_timeout")
    missing = [key for key in required if not settings.get(key)]
    if missing:
        raise EmbeddingError(
            "嵌入配置缺失：" + ", ".join(missing)
            + "；请在 .env 设置 STUDYAGENT_EMBED_*"
        )
    return {
        "base_url": str(settings["embed_base_url"]),
        "model": str(settings["embed_model"]),
        "api_key": str(settings["embed_api_key"]),
        "timeout": float(settings["embed_timeout"]),
        "expected_dim": int(settings["embed_dim"]),
    }
