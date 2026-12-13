"""user favorites

Revision ID: f6c0e3d8b4a2
Revises: e5b9d2c7a3f1
Create Date: 2026-12-14 00:20:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f6c0e3d8b4a2"
down_revision: str | None = "e5b9d2c7a3f1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _table_exists() -> bool:
    inspector = sa.inspect(op.get_bind())
    return "user_favorites" in inspector.get_table_names()


def upgrade() -> None:
    """新建用户收藏表。"""
    if _table_exists():
        return

    op.create_table(
        "user_favorites",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("item_id", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["item_id"], ["items.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "item_id", name="uq_user_favorite_item"),
    )
    op.create_index(
        "ix_user_favorites_user_id", "user_favorites", ["user_id"], unique=False
    )
    op.create_index(
        "ix_user_favorites_item_id", "user_favorites", ["item_id"], unique=False
    )
    op.create_index(
        "ix_user_favorites_user_created",
        "user_favorites",
        ["user_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    """不执行破坏性回滚：保留收藏数据。"""
    return None
