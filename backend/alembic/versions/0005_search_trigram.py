"""Index substring search over document chunks."""

from alembic import op

revision = "0005_search_trigram"
down_revision = "0004_refresh_families"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.create_index(
        "ix_chunks_text_trgm", "document_chunks", ["text"],
        postgresql_using="gin", postgresql_ops={"text": "gin_trgm_ops"},
    )


def downgrade() -> None:
    op.drop_index("ix_chunks_text_trgm", table_name="document_chunks")
