"""M120 配置：路径、模型、离线开关；全部可用环境变量覆盖。"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]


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
    seed_path: Path = field(default_factory=lambda: PROJECT_ROOT / "data" / "seed.sql")
    model: str = "gpt-4o-mini"
    api_key: str = ""
    base_url: str = ""
    offline: bool = False
    max_steps: int = 8
    temperature: float = 0.2
    timeout_seconds: float = 30.0
    retries: int = 2
    confirm_ttl_seconds: int = 900
    echo_log: bool = False


def load_config(offline: bool | None = None, model: str | None = None) -> Config:
    _load_dotenv()
    env_offline = os.getenv("STUDYAGENT_OFFLINE", "").strip() in {"1", "true", "yes"}
    config = Config(
        model=model or os.getenv("STUDYAGENT_MODEL", "gpt-4o-mini"),
        api_key=os.getenv("OPENAI_API_KEY", "").strip(),
        base_url=os.getenv("OPENAI_BASE_URL", "").strip(),
        offline=env_offline if offline is None else offline,
        max_steps=int(os.getenv("STUDYAGENT_MAX_STEPS", "8")),
        temperature=float(os.getenv("STUDYAGENT_TEMPERATURE", "0.2")),
        timeout_seconds=float(os.getenv("STUDYAGENT_TIMEOUT", "30")),
        retries=int(os.getenv("STUDYAGENT_RETRIES", "2")),
        echo_log=os.getenv("STUDYAGENT_LOG_ECHO", "").strip() in {"1", "true", "yes"},
    )
    db_override = os.getenv("STUDYAGENT_DB", "").strip()
    if db_override:
        config.db_path = Path(db_override)
    log_override = os.getenv("STUDYAGENT_LOG", "").strip()
    if log_override:
        config.log_path = Path(log_override)
    return config
