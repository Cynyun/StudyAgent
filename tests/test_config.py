import pytest

import app.config as config_module
from app.config import load_config
from services.embedding_client import EmbeddingError, embedding_config


def test_embedding_settings_are_read_from_env(monkeypatch):
    monkeypatch.setenv("STUDYAGENT_EMBED_BASE_URL", "http://127.0.0.1:9999/v1")
    monkeypatch.setenv("STUDYAGENT_EMBED_MODEL", "custom-embed-model")
    monkeypatch.setenv("STUDYAGENT_EMBED_DIM", "512")
    monkeypatch.setenv("STUDYAGENT_EMBED_API_KEY", "custom-key")
    monkeypatch.setenv("STUDYAGENT_EMBED_TIMEOUT", "9")

    config = load_config(offline=True)

    assert config.embed_base_url == "http://127.0.0.1:9999/v1"
    assert config.embed_model == "custom-embed-model"
    assert config.embed_dim == 512
    assert config.embed_api_key == "custom-key"
    assert config.embed_timeout_seconds == 9.0
    assert config.rag_settings()["embed_base_url"] == "http://127.0.0.1:9999/v1"


def test_embedding_client_requires_explicit_settings():
    with pytest.raises(EmbeddingError):
        embedding_config({})


def test_default_model_and_legacy_override(monkeypatch):
    # 隔离真实 .env，只验证环境变量优先级
    monkeypatch.setattr(config_module, "_load_dotenv", lambda: None)
    monkeypatch.delenv("STUDYAGENT_MODEL", raising=False)
    monkeypatch.delenv("STUDYAGENT_DEFAULT_MODEL", raising=False)
    monkeypatch.setenv("STUDYAGENT_DEFAULT_MODEL", "default-model")

    config = load_config(offline=True)
    assert config.default_model == "default-model"
    assert config.model == "default-model"

    monkeypatch.setenv("STUDYAGENT_MODEL", "legacy-model")
    config = load_config(offline=True)
    assert config.default_model == "default-model"
    assert config.model == "legacy-model"

    config = load_config(offline=True, model="cli-model")
    assert config.model == "cli-model"
