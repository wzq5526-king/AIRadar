"""research report pdf/docx attachments

Revision ID: e5b9d2c7a3f1
Revises: d4a8f1c6b2e9
Create Date: 2026-12-11 22:05:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e5b9d2c7a3f1"
down_revision: str | None = "d4a8f1c6b2e9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _columns() -> set[str]:
    inspector = sa.inspect(op.get_bind())
    return {c["name"] for c in inspector.get_columns("research_reports")}


def upgrade() -> None:
    """expand-only：只新增列，不改写既有数据。"""
    existing = _columns()

    if "pdf_path" not in existing:
        op.add_column(
            "research_reports",
            sa.Column("pdf_path", sa.String(length=512), nullable=True),
        )

    if "docx_path" not in existing:
        op.add_column(
            "research_reports",
            sa.Column("docx_path", sa.String(length=512), nullable=True),
        )


def downgrade() -> None:
    """不执行破坏性回滚：保留列，避免历史报告的附件路径丢失。"""
    return None
