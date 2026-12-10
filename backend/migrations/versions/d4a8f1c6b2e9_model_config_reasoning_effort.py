"""model config reasoning effort and max tokens

Revision ID: d4a8f1c6b2e9
Revises: c9f3a7d21e45
Create Date: 2026-12-10 11:45:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d4a8f1c6b2e9"
down_revision: str | None = "c9f3a7d21e45"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _columns() -> list[str]:
    inspector = sa.inspect(op.get_bind())
    return {c["name"] for c in inspector.get_columns("model_configs")}


def upgrade() -> None:
    """expand-only：只新增列，不改写既有数据。"""
    existing = _columns()

    if "max_tokens" not in existing:
        op.add_column(
            "model_configs",
            sa.Column(
                "max_tokens",
                sa.Integer(),
                nullable=False,
                server_default="1024",
            ),
        )

    if "reasoning_effort" not in existing:
        op.add_column(
            "model_configs",
            sa.Column(
                "reasoning_effort",
                sa.String(length=16),
                nullable=False,
                server_default="low",
            ),
        )


def downgrade() -> None:
    """不执行破坏性回滚：保留列，避免历史任务引用的配置字段丢失。"""
    return None
