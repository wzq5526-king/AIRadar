"""add item translation and category

Revision ID: b8c4e2f19a23
Revises: 11bfdb27eae1
Create Date: 2026-12-09 11:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b8c4e2f19a23"
down_revision: str | None = "11bfdb27eae1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("items", schema=None) as batch_op:
        batch_op.add_column(sa.Column("title_zh", sa.String(length=512), nullable=True))
        batch_op.add_column(sa.Column("categories", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("items", schema=None) as batch_op:
        batch_op.drop_column("categories")
        batch_op.drop_column("title_zh")
