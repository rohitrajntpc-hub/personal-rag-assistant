"""Refresh-token session families and access-token password revocation.

Revision ID: 0004_refresh_families
Revises: 0003_advanced_platform
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0004_refresh_families"
down_revision: str | None = "0003_advanced_platform"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID_T = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.add_column("refresh_tokens", sa.Column("family_id", UUID_T, nullable=True))
    op.create_index("ix_refresh_tokens_family_id", "refresh_tokens", ["family_id"])
    op.add_column("users", sa.Column("password_changed_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "password_changed_at")
    op.drop_index("ix_refresh_tokens_family_id", table_name="refresh_tokens")
    op.drop_column("refresh_tokens", "family_id")
