"""Track the last message included in a chat summary."""

import sqlalchemy as sa

from alembic import op

revision = "0006_chat_summary_cursor"
down_revision = "0005_search_trigram"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("conversations", sa.Column("summary_through_id", sa.Uuid(), nullable=True))


def downgrade() -> None:
    op.drop_column("conversations", "summary_through_id")
