"""Advanced AI platform: Memory 2.0, verification, multimodal assets, graph,
study, productivity, voice privacy, research reports and observability.

Revision ID: 0003_advanced_platform
Revises: 0002_concurrency_guards
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0003_advanced_platform"
down_revision: str | None = "0002_concurrency_guards"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID_T = postgresql.UUID(as_uuid=True)
JSONB_T = postgresql.JSONB(astext_type=sa.Text())


def _ts(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def _pk() -> sa.Column:
    return sa.Column("id", UUID_T, primary_key=True)


def _user_fk(ondelete: str = "CASCADE", nullable: bool = False) -> sa.Column:
    return sa.Column(
        "user_id", UUID_T, sa.ForeignKey("users.id", ondelete=ondelete), nullable=nullable
    )


def upgrade() -> None:
    # --- Memory 2.0 ---
    for col in (
        sa.Column("importance", sa.Float(), nullable=False, server_default="0.5"),
        sa.Column("status", sa.String(20), nullable=False, server_default="approved"),
        sa.Column("source_type", sa.String(20), nullable=False, server_default="manual"),
        sa.Column("superseded_by", UUID_T, nullable=True),
    ):
        op.add_column("memories", col)
    op.create_index("ix_memories_user_status", "memories", ["user_id", "status"])

    op.create_table(
        "memory_history",
        _pk(),
        _user_fk(),
        sa.Column("memory_id", UUID_T, sa.ForeignKey("memories.id", ondelete="CASCADE"), nullable=False),
        sa.Column("action", sa.String(30), nullable=False),
        sa.Column("old_content", sa.Text(), nullable=True),
        sa.Column("new_content", sa.Text(), nullable=True),
        sa.Column("old_category", sa.String(50), nullable=True),
        sa.Column("new_category", sa.String(50), nullable=True),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        _ts("created_at"),
    )
    op.create_index("ix_memory_history_user_id", "memory_history", ["user_id"])
    op.create_index("ix_memory_history_memory_created", "memory_history", ["memory_id", "created_at"])

    # --- Source verification ---
    op.create_table(
        "answer_verifications",
        _pk(),
        _user_fk(),
        sa.Column("message_id", UUID_T, sa.ForeignKey("messages.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("claims", JSONB_T, nullable=False, server_default="[]"),
        sa.Column("coverage_score", sa.Float(), nullable=False, server_default="0"),
        sa.Column("retrieval_confidence", sa.Float(), nullable=False, server_default="0"),
        sa.Column("unsupported", JSONB_T, nullable=False, server_default="[]"),
        sa.Column("conflicts", JSONB_T, nullable=False, server_default="[]"),
        sa.Column("evidence", JSONB_T, nullable=False, server_default="[]"),
        _ts("created_at"),
    )
    op.create_index("ix_answer_verifications_user_id", "answer_verifications", ["user_id"])
    op.create_index("ix_answer_verifications_user_created", "answer_verifications", ["user_id", "created_at"])

    # --- Multimodal assets ---
    op.create_table(
        "document_assets",
        _pk(),
        sa.Column("document_id", UUID_T, sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
        _user_fk(),
        sa.Column("page_number", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("bbox", JSONB_T, nullable=True),
        sa.Column("data", JSONB_T, nullable=False, server_default="{}"),
        sa.Column("storage_path", sa.String(1000), nullable=True),
        sa.Column("mime_type", sa.String(100), nullable=True),
        _ts("created_at"),
    )
    op.create_index("ix_document_assets_document_id", "document_assets", ["document_id"])
    op.create_index("ix_document_assets_user_id", "document_assets", ["user_id"])
    op.create_index("ix_document_assets_doc_page", "document_assets", ["document_id", "page_number"])

    # --- Personal knowledge graph ---
    op.create_table(
        "graph_entities",
        _pk(),
        _user_fk(),
        sa.Column("name", sa.String(250), nullable=False),
        sa.Column("canonical_name", sa.String(250), nullable=False),
        sa.Column("entity_type", sa.String(50), nullable=False, server_default="concept"),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("aliases", JSONB_T, nullable=False, server_default="[]"),
        sa.Column("merged_into_id", UUID_T, sa.ForeignKey("graph_entities.id", ondelete="SET NULL"), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
    )
    op.create_index("ix_graph_entities_user_id", "graph_entities", ["user_id"])
    op.create_index("ix_graph_entities_user_type", "graph_entities", ["user_id", "entity_type"])
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_graph_entities_user_canonical "
        "ON graph_entities (user_id, canonical_name) WHERE merged_into_id IS NULL"
    )

    op.create_table(
        "graph_relationships",
        _pk(),
        _user_fk(),
        sa.Column("source_entity_id", UUID_T, sa.ForeignKey("graph_entities.id", ondelete="CASCADE"), nullable=False),
        sa.Column("target_entity_id", UUID_T, sa.ForeignKey("graph_entities.id", ondelete="CASCADE"), nullable=False),
        sa.Column("relation", sa.String(80), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0.7"),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        _ts("created_at"),
        _ts("updated_at"),
    )
    op.create_index("ix_graph_relationships_user", "graph_relationships", ["user_id", "status"])
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_graph_relationships_edge "
        "ON graph_relationships (user_id, source_entity_id, target_entity_id, relation) "
        "WHERE status = 'active'"
    )

    op.create_table(
        "graph_relationship_sources",
        _pk(),
        sa.Column("relationship_id", UUID_T, sa.ForeignKey("graph_relationships.id", ondelete="CASCADE"), nullable=False),
        _user_fk(),
        sa.Column("source_type", sa.String(20), nullable=False),
        sa.Column("document_id", UUID_T, nullable=True),
        sa.Column("chunk_id", UUID_T, nullable=True),
        sa.Column("memory_id", UUID_T, nullable=True),
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column("snippet", sa.Text(), nullable=False, server_default=""),
        _ts("created_at"),
    )
    op.create_index("ix_graph_relationship_sources_user_id", "graph_relationship_sources", ["user_id"])
    op.create_index("ix_graph_rel_sources_rel", "graph_relationship_sources", ["relationship_id"])

    # --- Research & document comparisons ---
    op.create_table(
        "research_reports",
        _pk(),
        _user_fk(),
        sa.Column("execution_id", UUID_T, sa.ForeignKey("agent_executions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("markdown", sa.Text(), nullable=False, server_default=""),
        sa.Column("sections", JSONB_T, nullable=False, server_default="[]"),
        sa.Column("gaps", JSONB_T, nullable=False, server_default="[]"),
        sa.Column("sources", JSONB_T, nullable=False, server_default="[]"),
        sa.Column("citations", JSONB_T, nullable=False, server_default="[]"),
        sa.Column("language", sa.String(10), nullable=False, server_default="en"),
        _ts("created_at"),
    )
    op.create_index("ix_research_reports_user_id", "research_reports", ["user_id"])
    op.create_index("ix_research_reports_user_created", "research_reports", ["user_id", "created_at"])

    op.create_table(
        "document_comparisons",
        _pk(),
        _user_fk(),
        sa.Column("title", sa.String(250), nullable=False, server_default=""),
        sa.Column("document_ids", JSONB_T, nullable=False, server_default="[]"),
        sa.Column("markdown", sa.Text(), nullable=False, server_default=""),
        sa.Column("similarities", JSONB_T, nullable=False, server_default="[]"),
        sa.Column("differences", JSONB_T, nullable=False, server_default="[]"),
        sa.Column("contradictions", JSONB_T, nullable=False, server_default="[]"),
        sa.Column("facts", JSONB_T, nullable=False, server_default="[]"),
        sa.Column("citations", JSONB_T, nullable=False, server_default="[]"),
        _ts("created_at"),
    )
    op.create_index("ix_comparisons_user_created", "document_comparisons", ["user_id", "created_at"])

    # --- Study mode ---
    op.create_table(
        "study_decks",
        _pk(),
        _user_fk(),
        sa.Column("title", sa.String(250), nullable=False),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("language", sa.String(10), nullable=False, server_default="en"),
        sa.Column("difficulty", sa.String(20), nullable=False, server_default="medium"),
        sa.Column("document_ids", JSONB_T, nullable=False, server_default="[]"),
        sa.Column("items", JSONB_T, nullable=False, server_default="[]"),
        sa.Column("source_citations", JSONB_T, nullable=False, server_default="[]"),
        _ts("created_at"),
        _ts("updated_at"),
    )
    op.create_index("ix_study_decks_user_created", "study_decks", ["user_id", "created_at"])

    op.create_table(
        "study_progress",
        _pk(),
        _user_fk(),
        sa.Column("deck_id", UUID_T, sa.ForeignKey("study_decks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("item_id", sa.String(100), nullable=False),
        sa.Column("box", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("repetitions", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("ease_factor", sa.Float(), nullable=False, server_default="2.5"),
        sa.Column("next_review_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("last_score", sa.Float(), nullable=False, server_default="0"),
        _ts("updated_at"),
        sa.UniqueConstraint("user_id", "deck_id", "item_id", name="uq_study_progress_item"),
    )
    op.create_index("ix_study_progress_review", "study_progress", ["user_id", "next_review_at"])

    # --- Productivity ---
    op.create_table(
        "action_items",
        _pk(),
        _user_fk(),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("source_type", sa.String(20), nullable=False, server_default="conversation"),
        sa.Column("conversation_id", UUID_T, nullable=True),
        sa.Column("message_id", UUID_T, nullable=True),
        sa.Column("document_id", UUID_T, nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="open"),
        sa.Column("due_hint", sa.String(100), nullable=False, server_default=""),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0.7"),
        _ts("created_at"),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_action_items_user_status", "action_items", ["user_id", "status"])

    op.create_table(
        "briefings",
        _pk(),
        _user_fk(),
        sa.Column("period", sa.String(20), nullable=False, server_default="daily"),
        sa.Column("markdown", sa.Text(), nullable=False, server_default=""),
        sa.Column("sections", JSONB_T, nullable=False, server_default="{}"),
        sa.Column("stats", JSONB_T, nullable=False, server_default="{}"),
        sa.Column("range_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("range_end", sa.DateTime(timezone=True), nullable=False),
        _ts("created_at"),
    )
    op.create_index("ix_briefings_user_created", "briefings", ["user_id", "created_at"])

    # --- Voice privacy ---
    op.create_table(
        "voice_sessions",
        _pk(),
        _user_fk(),
        sa.Column("language", sa.String(20), nullable=False, server_default="auto"),
        sa.Column("mode", sa.String(20), nullable=False, server_default="chat"),
        sa.Column("privacy", sa.String(20), nullable=False, server_default="ephemeral"),
        sa.Column("transcript", JSONB_T, nullable=False, server_default="[]"),
        _ts("created_at"),
        _ts("updated_at"),
    )
    op.create_index("ix_voice_sessions_user_created", "voice_sessions", ["user_id", "created_at"])

    # --- Security & observability ---
    op.create_table(
        "audit_logs",
        _pk(),
        _user_fk(ondelete="SET NULL", nullable=True),
        sa.Column("action", sa.String(80), nullable=False),
        sa.Column("resource_type", sa.String(50), nullable=False, server_default=""),
        sa.Column("resource_id", sa.String(100), nullable=False, server_default=""),
        sa.Column("metadata", JSONB_T, nullable=False, server_default="{}"),
        sa.Column("ip_address", sa.String(64), nullable=False, server_default=""),
        _ts("created_at"),
    )
    op.create_index("ix_audit_logs_user_id", "audit_logs", ["user_id"])
    op.create_index("ix_audit_logs_action", "audit_logs", ["action"])
    op.create_index("ix_audit_logs_user_created", "audit_logs", ["user_id", "created_at"])

    op.create_table(
        "llm_usage_logs",
        _pk(),
        _user_fk(ondelete="SET NULL", nullable=True),
        sa.Column("provider", sa.String(30), nullable=False),
        sa.Column("model", sa.String(120), nullable=False, server_default=""),
        sa.Column("operation", sa.String(50), nullable=False, server_default="chat"),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("completion_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("estimated_cost_usd", sa.Float(), nullable=False, server_default="0"),
        sa.Column("latency_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(20), nullable=False, server_default="success"),
        sa.Column("error", sa.Text(), nullable=True),
        _ts("created_at"),
    )
    op.create_index("ix_llm_usage_user_created", "llm_usage_logs", ["user_id", "created_at"])


def downgrade() -> None:
    op.drop_table("llm_usage_logs")
    op.drop_table("audit_logs")
    op.drop_table("voice_sessions")
    op.drop_table("briefings")
    op.drop_table("action_items")
    op.drop_table("study_progress")
    op.drop_table("study_decks")
    op.drop_table("document_comparisons")
    op.drop_table("research_reports")
    op.drop_table("graph_relationship_sources")
    op.drop_table("graph_relationships")
    op.execute("DROP INDEX IF EXISTS uq_graph_entities_user_canonical")
    op.drop_table("graph_entities")
    op.drop_table("document_assets")
    op.drop_table("answer_verifications")
    op.drop_table("memory_history")
    op.drop_index("ix_memories_user_status", table_name="memories")
    op.drop_column("memories", "superseded_by")
    op.drop_column("memories", "source_type")
    op.drop_column("memories", "status")
    op.drop_column("memories", "importance")
