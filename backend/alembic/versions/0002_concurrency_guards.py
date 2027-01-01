"""Concurrency guards: document generation, duplicate prevention.

Revision ID: 0002_concurrency_guards
Revises: 0001_initial
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0002_concurrency_guards"
down_revision: str | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "documents",
        sa.Column("generation", sa.Integer(), nullable=False, server_default="0"),
    )
    # Prevent concurrent identical uploads from creating duplicate documents.
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_documents_user_sha_active "
        "ON documents (user_id, sha256) WHERE deleted_at IS NULL"
    )
    # Prevent concurrent memory extraction from creating duplicate memories.
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_memories_user_content_hash "
        "ON memories (user_id, md5(content)) WHERE deleted_at IS NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_memories_user_content_hash")
    op.execute("DROP INDEX IF EXISTS uq_documents_user_sha_active")
    op.drop_column("documents", "generation")
