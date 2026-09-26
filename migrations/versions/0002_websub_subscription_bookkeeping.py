"""Aggiunge il bookkeeping della subscription WebSub a sources (PLAN §3, WP-06).

Revision ID: 0002
Revises: 0001
Create Date: 2026-09-26 14:03:50.299286
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:

    op.add_column(
        "sources", sa.Column("websub_subscribed_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("sources", sa.Column("websub_lease_seconds", sa.Integer(), nullable=True))


def downgrade() -> None:

    op.drop_column("sources", "websub_lease_seconds")
    op.drop_column("sources", "websub_subscribed_at")
