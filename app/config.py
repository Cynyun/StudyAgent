"""M120 配置：路径、模型、离线开关；全部可用环境变量覆盖。"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]

# 嵌入服务默认值：只作为未在 .env / 环境变量中配置时的回退。
DEFAULT_EMBED_BASE_URL = "http://127.0.0.1:1234/v1"
DEFAULT_EMBED_MODEL = "text-embedding-nomic-embed-text-v1.5"
DEFAULT_EMBED_DIM = 768
DEFAULT_EMBED_API_KEY = "local"
DEFAULT_EMBED_TIMEOUT = 20.0
DEFAULT_RAG_THRESHOLD = 0.73
DEFAULT_RAG_TOP_K = 5
DEFAULT_RAG_CANDIDATES = 30


def _load_dotenv() -> None:
    try:
        from dotenv import load_dotenv

        load_dotenv(PROJECT_ROOT / ".env")
    except Exception:
        pass


@dataclass
class Config:
    project_root: Path = PROJECT_ROOT
    db_path: Path = field(default_factory=lambda: PROJECT_ROOT / "data" / "study.db")
    log_path: Path = field(default_factory=lambda: PROJECT_ROOT / "logs" / "run.jsonl")
    schema_path: Path = field(default_factory=lambda: PROJECT_ROOT / "data" / "schema.sql")
    rag_schema_path: Path = field(default_factory=lambda: PROJECT_ROOT / "data" / "rag_schema.sql")
    seed_path: Path = field(default_factory=lambda: PROJECT_ROOT / "data" / "seed.sql")
    materials_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "materials")
    attachments_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "data" / "attachments")
    capabilities_path: Path = field(
        default_factory=lambda: PROJECT_ROOT / "config" / "model_capabilities.json"
    )
    model: str = "gpt-4o-mini"
    default_model: str = "gpt-4o-mini"
    api_key: str = ""
    base_url: str = ""
    offline: bool = False
    max_steps: int = 8
    temperature: float = 0.2
    timeout_seconds: float = 30.0
    retries: int = 2
    confirm_ttl_seconds: int = 900
    echo_log: bool = False
    # RAG（M440/M441/M870）：全部可用环境变量覆盖
    embed_base_url: str = DEFAULT_EMBED_BASE_URL
    embed_model: str = DEFAULT_EMBED_MODEL
    embed_dim: int = DEFAULT_EMBED_DIM
    embed_api_key: str = DEFAULT_EMBED_API_KEY
    embed_timeout_seconds: float = DEFAULT_EMBED_TIMEOUT
    rag_threshold: float = DEFAULT_RAG_THRESHOLD
    rag_top_k: int = DEFAULT_RAG_TOP_K
    rag_candidates: int = DEFAULT_RAG_CANDIDATES
    rag_rerank: bool = True

    def rag_settings(self) -> dict[str, object]:
        """传给 tools/materials.py 的检索参数；不把配置对象泄进工具层。"""
        return {
            "embed_base_url": self.embed_base_url,
            "embed_model": self.embed_model,
            "embed_dim": self.embed_dim,
            "embed_api_key": self.embed_api_key,
            "embed_timeout": self.embed_timeout_seconds,
            "threshold": self.rag_threshold,
            "top_k": self.rag_top_k,
            "candidates": self.rag_candidates,
            "rerank": self.rag_rerank,
        }


def load_config(offline: bool | None = None, model: str | None = None) -> Config:
    _load_dotenv()
    env_offline = os.getenv("STUDYAGENT_OFFLINE", "").strip() in {"1", "true", "yes"}
    legacy_model = os.getenv("STUDYAGENT_MODEL", "").strip()
    default_model = (
        os.getenv("STUDYAGENT_DEFAULT_MODEL", "").strip()
        or legacy_model
        or "gpt-4o-mini"
    )
    config = Config(
        # 优先级：--model > STUDYAGENT_MODEL（兼容旧配置）> 新默认参数。
        model=model or legacy_model or default_model,
        default_model=default_model,
        api_key=os.getenv("OPENAI_API_KEY", "").strip(),
        base_url=os.getenv("OPENAI_BASE_URL", "").strip(),
        offline=env_offline if offline is None else offline,
        max_steps=int(os.getenv("STUDYAGENT_MAX_STEPS", "8")),
        temperature=float(os.getenv("STUDYAGENT_TEMPERATURE", "0.2")),
        timeout_seconds=float(os.getenv("STUDYAGENT_TIMEOUT", "30")),
        retries=int(os.getenv("STUDYAGENT_RETRIES", "2")),
        echo_log=os.getenv("STUDYAGENT_LOG_ECHO", "").strip() in {"1", "true", "yes"},
        embed_base_url=os.getenv("STUDYAGENT_EMBED_BASE_URL", DEFAULT_EMBED_BASE_URL).strip(),
        embed_model=os.getenv("STUDYAGENT_EMBED_MODEL", DEFAULT_EMBED_MODEL).strip(),
        embed_dim=int(os.getenv("STUDYAGENT_EMBED_DIM", str(DEFAULT_EMBED_DIM))),
        embed_api_key=os.getenv("STUDYAGENT_EMBED_API_KEY", DEFAULT_EMBED_API_KEY).strip(),
        embed_timeout_seconds=float(os.getenv("STUDYAGENT_EMBED_TIMEOUT", str(DEFAULT_EMBED_TIMEOUT))),
        rag_threshold=float(os.getenv("STUDYAGENT_RAG_THRESHOLD", str(DEFAULT_RAG_THRESHOLD))),
        rag_top_k=int(os.getenv("STUDYAGENT_RAG_TOP_K", str(DEFAULT_RAG_TOP_K))),
        rag_candidates=int(os.getenv("STUDYAGENT_RAG_CANDIDATES", str(DEFAULT_RAG_CANDIDATES))),
        rag_rerank=os.getenv("STUDYAGENT_RERANK", "1").strip() in {"1", "true", "yes"},
    )
    db_override = os.getenv("STUDYAGENT_DB", "").strip()
    if db_override:
        config.db_path = Path(db_override)
    log_override = os.getenv("STUDYAGENT_LOG", "").strip()
    if log_override:
        config.log_path = Path(log_override)
    materials_override = os.getenv("STUDYAGENT_MATERIALS", "").strip()
    if materials_override:
        config.materials_dir = Path(materials_override)
    attachments_override = os.getenv("STUDYAGENT_ATTACHMENTS", "").strip()
    if attachments_override:
        config.attachments_dir = Path(attachments_override)
    capabilities_override = os.getenv("STUDYAGENT_CAPABILITIES", "").strip()
    if capabilities_override:
        config.capabilities_path = Path(capabilities_override)
    return config
