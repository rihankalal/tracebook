"""chat log details

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-29

Adds to chat_logs what is needed to measure answer quality later: the mode the answer was given
in (history or general), the fixed SQL tool used if any, the ticket ids the answer actually
cited (a subset of retrieved_ticket_ids), and when feedback was given.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "chat_logs",
        sa.Column("mode", sa.String(length=20), server_default="general", nullable=False),
    )
    op.add_column("chat_logs", sa.Column("tool", sa.String(length=50), nullable=True))
    op.add_column(
        "chat_logs",
        sa.Column(
            "cited_ticket_ids",
            postgresql.ARRAY(sa.Integer()),
            server_default="{}",
            nullable=False,
        ),
    )
    op.add_column("chat_logs", sa.Column("feedback_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        op.f("ck_chat_logs_mode_valid"), "chat_logs", "mode IN ('history', 'general')"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_chat_logs_mode_valid"), "chat_logs", type_="check")
    op.drop_column("chat_logs", "feedback_at")
    op.drop_column("chat_logs", "cited_ticket_ids")
    op.drop_column("chat_logs", "tool")
    op.drop_column("chat_logs", "mode")
