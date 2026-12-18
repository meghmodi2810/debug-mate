"""Add conversation metadata columns and conversation_messages table.

Revision ID: 0002_conversation_support
Revises: 0001_initial_schema
Create Date: 2026-12-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_conversation_support"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "analyses",
        sa.Column("title", sa.String(length=255), nullable=False, server_default=""),
    )
    op.add_column(
        "analyses",
        sa.Column("submission_type", sa.String(length=32), nullable=False, server_default="code"),
    )
    op.add_column(
        "analyses",
        sa.Column("input_preview", sa.Text(), nullable=False, server_default=""),
    )

    op.create_table(
        "conversation_messages",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "analysis_id",
            sa.String(length=36),
            sa.ForeignKey("analyses.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String(length=24), nullable=False),
        sa.Column("message_kind", sa.String(length=32), nullable=False, server_default="chat"),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_conversation_messages_analysis_id",
        "conversation_messages",
        ["analysis_id"],
    )
    op.create_index(
        "ix_conversation_messages_created_at",
        "conversation_messages",
        ["created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_conversation_messages_created_at", table_name="conversation_messages")
    op.drop_index("ix_conversation_messages_analysis_id", table_name="conversation_messages")
    op.drop_table("conversation_messages")
    op.drop_column("analyses", "input_preview")
    op.drop_column("analyses", "submission_type")
    op.drop_column("analyses", "title")
