"""Alembic 全新安装、旧库升级与重复执行测试。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from airadar.core.config import get_settings


def _config(database: Path) -> Config:
    backend = Path(__file__).resolve().parents[1]
    config = Config(str(backend / "alembic.ini"))
    config.set_main_option("script_location", str(backend / "migrations"))
    settings = get_settings()
    settings.database_url = f"sqlite:///{database}"
    return config


def test_fresh_install_creates_iteration_schema(tmp_path):
    database = tmp_path / "fresh.db"
    command.upgrade(_config(database), "head")
    engine = create_engine(f"sqlite:///{database}")
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    assert {"model_configs", "transport_challenges", "source_registry", "entity_candidates", "user_subscriptions"}.issubset(tables)
    item_columns = {column["name"] for column in inspector.get_columns("items")}
    assert {"primary_type", "event_type", "actionability_score", "content_hash"}.issubset(item_columns)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT COUNT(*) FROM entities")).scalar() >= 2


def test_existing_items_survive_upgrade_and_backfill(tmp_path):
    database = tmp_path / "upgrade.db"
    config = _config(database)
    command.upgrade(config, "b8c4e2f19a23")
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO items (title, url, canonical_url, source, source_tier, score, tags, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)",
            ("Language model paper", "https://arxiv.org/abs/old", "https://arxiv.org/abs/old", "arxiv_cs", "official", 0.8, "[]"),
        )
        connection.commit()
    command.upgrade(config, "head")
    command.upgrade(config, "head")
    engine = create_engine(f"sqlite:///{database}")
    with engine.connect() as connection:
        row = connection.execute(text("SELECT title, primary_type, source_authority_score FROM items")).one()
        assert row.title == "Language model paper"
        assert row.primary_type == "research"
        assert row.source_authority_score == 0.8
        assert connection.execute(text("SELECT COUNT(*) FROM items")).scalar() == 1
        seeds = {row[0] for row in connection.execute(text("SELECT name FROM entities")).all()}
        assert {"Coze", "Dify"}.issubset(seeds)
