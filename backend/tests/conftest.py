"""测试夹具：使用内存 SQLite，隔离外部依赖。"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

tmp_dir = tempfile.mkdtemp(prefix="airadar-test-")
os.environ.setdefault("APP_ENV", "test")
os.environ["DATABASE_URL"] = f"sqlite:///{Path(tmp_dir) / 'test.db'}"
os.environ["EVIDENCE_DIR"] = str(Path(tmp_dir) / "evidence")
os.environ["CACHE_DIR"] = str(Path(tmp_dir) / "cache")
os.environ["REPORT_DIR"] = str(Path(tmp_dir) / "reports")
os.environ["TRANSPORT_PRIVATE_KEY_FILE"] = str(Path(tmp_dir) / "security" / "transport.key")
os.environ["LLM_BASE_URL"] = ""
os.environ["LLM_API_KEY"] = ""

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from airadar.api.security import hash_password  # noqa: E402
from airadar.storage.db import get_engine, init_db, session_scope  # noqa: E402
from airadar.storage.models import Base, Item, ModelConfig, User  # noqa: E402


@pytest.fixture(autouse=True)
def reset_db():
    engine = get_engine()
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def app() -> FastAPI:
    from airadar.api.main import create_app

    init_db()
    return create_app()


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def admin_user() -> User:
    with session_scope() as db:
        user = User(
            username="admin",
            password_hash=hash_password("admin-password-123"),
            role="admin",
            status="active",
        )
        db.add(user)
        db.flush()
        return user


@pytest.fixture
def normal_user() -> User:
    with session_scope() as db:
        user = User(
            username="alice",
            password_hash=hash_password("alice-password-123"),
            role="user",
            status="active",
        )
        db.add(user)
        db.flush()
        return user


@pytest.fixture
def second_user() -> User:
    with session_scope() as db:
        user = User(
            username="bob",
            password_hash=hash_password("bob-password-123"),
            role="user",
            status="active",
        )
        db.add(user)
        db.flush()
        return user


@pytest.fixture
def model_config() -> ModelConfig:
    with session_scope() as db:
        config = ModelConfig(
            name="test-default",
            base_url="https://llm.example.com",
            api_key="sk-test-default",
            fast_model="fast-v1",
            research_model="research-v1",
            enabled=True,
            is_default=True,
        )
        db.add(config)
        db.flush()
        return config


@pytest.fixture
def sample_item() -> Item:
    with session_scope() as db:
        item = Item(
            title="示例模型发布 v1.0",
            url="https://example.com/release/v1.0",
            canonical_url="https://example.com/release/v1.0",
            summary="一个用于测试的示例资讯",
            source="example",
            source_tier="official",
            score=0.9,
            tags=["model"],
        )
        db.add(item)
        db.flush()
        return item
