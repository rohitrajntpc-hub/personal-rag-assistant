"""Initial schema with pgvector

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

from alembic import op
from app.core.config import settings

revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID_T = postgresql.UUID(as_uuid=True)
JSONB_T = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "users",
        sa.Column("id", UUID_T, primary_key=True),
        sa.Column("email", sa.String(320), nullable=False, unique=True),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, default=True),
        sa.Column("is_verified", sa.Boolean(), nullable=False, default=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)

    op.create_table(
        "user_profiles",
        sa.Column("id", UUID_T, primary_key=True),
        sa.Column("user_id", UUID_T, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("display_name", sa.String(120), nullable=False, default=""),
        sa.Column("locale", sa.String(10), nullable=False, default="en"),
        sa.Column("bio", sa.Text(), nullable=False, default=""),
        sa.Column("preferences", JSONB_T, nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )

    op.create_table(
        "refresh_tokens",
        sa.Column("id", UUID_T, primary_key=True),
        sa.Column("user_id", UUID_T, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("user_agent", sa.String(300), nullable=False, default=""),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_refresh_tokens_user_id", "refresh_tokens", ["user_id"])
    op.create_index("ix_refresh_tokens_token_hash", "refresh_tokens", ["token_hash"], unique=True)

    op.create_table(
        "password_reset_tokens",
        sa.Column("id", UUID_T, primary_key=True),
        sa.Column("user_id", UUID_T, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_password_reset_tokens_user_id", "password_reset_tokens", ["user_id"])
    op.create_index("ix_password_reset_tokens_token_hash", "password_reset_tokens", ["token_hash"], unique=True)

    op.create_table(
        "collections",
        sa.Column("id", UUID_T, primary_key=True),
        sa.Column("user_id", UUID_T, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(150), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_collections_user_id", "collections", ["user_id"])
    op.create_index("ix_collections_user_name", "collections", ["user_id", "name"])

    op.create_table(
        "documents",
        sa.Column("id", UUID_T, primary_key=True),
        sa.Column("user_id", UUID_T, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("collection_id", UUID_T, sa.ForeignKey("collections.id", ondelete="SET NULL"), nullable=True),
        sa.Column("filename", sa.String(500), nullable=False),
        sa.Column("storage_path", sa.String(1000), nullable=False),
        sa.Column("content_type", sa.String(150), nullable=False),
        sa.Column("extension", sa.String(20), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("status", sa.String(30), nullable=False, default="queued"),
        sa.Column("page_count", sa.Integer(), nullable=False, default=0),
        sa.Column("chunk_size", sa.Integer(), nullable=False, default=1000),
        sa.Column("chunk_overlap", sa.Integer(), nullable=False, default=150),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("metadata", JSONB_T, nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_documents_user_id", "documents", ["user_id"])
    op.create_index("ix_documents_sha256", "documents", ["sha256"])
    op.create_index("ix_documents_status", "documents", ["status"])
    op.create_index("ix_documents_user_status", "documents", ["user_id", "status"])
    op.create_index("ix_documents_user_sha", "documents", ["user_id", "sha256"])

    op.create_table(
        "collection_documents",
        sa.Column("id", UUID_T, primary_key=True),
        sa.Column("collection_id", UUID_T, sa.ForeignKey("collections.id", ondelete="CASCADE"), nullable=False),
        sa.Column("document_id", UUID_T, sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("added_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("collection_id", "document_id", name="uq_collection_document"),
    )
    op.create_index("ix_collection_documents_collection_id", "collection_documents", ["collection_id"])
    op.create_index("ix_collection_documents_document_id", "collection_documents", ["document_id"])

    op.create_table(
        "document_chunks",
        sa.Column("id", UUID_T, primary_key=True),
        sa.Column("document_id", UUID_T, sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", UUID_T, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=False, default=1),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False, default=0),
        sa.Column("metadata", JSONB_T, nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_document_chunks_document_id", "document_chunks", ["document_id"])
    op.create_index("ix_document_chunks_user_id", "document_chunks", ["user_id"])
    op.create_index("ix_chunks_doc_idx", "document_chunks", ["document_id", "chunk_index"])
    op.create_index("ix_chunks_user_doc", "document_chunks", ["user_id", "document_id"])
    op.execute("CREATE INDEX ix_document_chunks_tsv ON document_chunks USING gin (to_tsvector('english', text))")

    op.create_table(
        "embeddings",
        sa.Column("id", UUID_T, primary_key=True),
        sa.Column("chunk_id", UUID_T, sa.ForeignKey("document_chunks.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("document_id", UUID_T, sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", UUID_T, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("vector", Vector(settings.embedding_dim), nullable=False),
        sa.Column("model_name", sa.String(200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.execute("CREATE INDEX ix_embeddings_vector_hnsw ON embeddings USING hnsw (vector vector_cosine_ops)")
    op.create_index("ix_embeddings_user_doc", "embeddings", ["user_id", "document_id"])

    op.create_table(
        "conversations",
        sa.Column("id", UUID_T, primary_key=True),
        sa.Column("user_id", UUID_T, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.String(300), nullable=False, default="New chat"),
        sa.Column("summary", sa.Text(), nullable=False, default=""),
        sa.Column("model", sa.String(120), nullable=False, default=""),
        sa.Column("selected_document_ids", JSONB_T, nullable=False, server_default="[]"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_conversations_user_id", "conversations", ["user_id"])
    op.create_index("ix_conversations_user_updated", "conversations", ["user_id", "updated_at"])

    op.create_table(
        "messages",
        sa.Column("id", UUID_T, primary_key=True),
        sa.Column("conversation_id", UUID_T, sa.ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", UUID_T, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role", sa.String(20), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("citations", JSONB_T, nullable=False, server_default="[]"),
        sa.Column("model", sa.String(120), nullable=False, default=""),
        sa.Column("token_count", sa.Integer(), nullable=False, default=0),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_messages_conv_created", "messages", ["conversation_id", "created_at"])

    op.create_table(
        "memories",
        sa.Column("id", UUID_T, primary_key=True),
        sa.Column("user_id", UUID_T, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("category", sa.String(50), nullable=False, default="personal_note"),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("source_conversation_id", UUID_T, nullable=True),
        sa.Column("confidence", sa.Float(), nullable=False, default=0.8),
        sa.Column("keywords", JSONB_T, nullable=False, server_default="[]"),
        sa.Column("access_count", sa.Integer(), nullable=False, default=0),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_memories_user_id", "memories", ["user_id"])
    op.create_index("ix_memories_user_category", "memories", ["user_id", "category"])

    op.create_table(
        "agent_executions",
        sa.Column("id", UUID_T, primary_key=True),
        sa.Column("user_id", UUID_T, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("agent_name", sa.String(80), nullable=False),
        sa.Column("input_data", JSONB_T, nullable=False, server_default="{}"),
        sa.Column("output_data", JSONB_T, nullable=False, server_default="{}"),
        sa.Column("status", sa.String(30), nullable=False, default="running"),
        sa.Column("tool_logs", JSONB_T, nullable=False, server_default="[]"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_agent_exec_user_created", "agent_executions", ["user_id", "created_at"])

    op.create_table(
        "usage_logs",
        sa.Column("id", UUID_T, primary_key=True),
        sa.Column("user_id", UUID_T, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event_type", sa.String(50), nullable=False),
        sa.Column("details", JSONB_T, nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_usage_user_created", "usage_logs", ["user_id", "created_at"])
    op.create_index("ix_usage_logs_event_type", "usage_logs", ["event_type"])


def downgrade() -> None:
    for table in [
        "usage_logs",
        "agent_executions",
        "memories",
        "messages",
        "conversations",
        "embeddings",
        "document_chunks",
        "collection_documents",
        "documents",
        "collections",
        "password_reset_tokens",
        "refresh_tokens",
        "user_profiles",
        "users",
    ]:
        op.drop_table(table)
