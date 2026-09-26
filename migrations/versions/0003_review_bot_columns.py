"""Aggiunge review_requested_at a clips e note a reviews (PLAN §5, WP-12).

Revision ID: 0003
Revises: 0002
Create Date: 2026-09-26 14:46:21.394553
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:

    op.add_column(
        "clips", sa.Column("review_requested_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("reviews", sa.Column("note", sa.Text(), nullable=True))


def downgrade() -> None:

    op.drop_column("reviews", "note")
    op.drop_column("clips", "review_requested_at")
