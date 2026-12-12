"""M860 pytest 公共夹具：临时数据库、闸门、注册表、离线客户端。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import load_config  # noqa: E402
from app.main import build_registry  # noqa: E402
from observability.logger import configure  # noqa: E402
from repositories.db import Database  # noqa: E402
from safety.confirmation import ConfirmGate  # noqa: E402


@pytest.fixture
def config():
    return load_config(offline=True)


@pytest.fixture
def db(tmp_path, config):
    configure(tmp_path / "run.jsonl")
    database = Database(tmp_path / "test.db")
    database.init_schema(config.schema_path)
    database.init_rag_schema(config.rag_schema_path)
    database.execute_script(config.seed_path)
    yield database
    database.close()


@pytest.fixture
def gate():
    return ConfirmGate(ttl_seconds=900)


@pytest.fixture
def registry():
    return build_registry()