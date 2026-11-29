"""ticket regression count

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-29

Adds tickets.regression_count: how many times a Resolved or Closed ticket was reopened by a new
occurrence of the same fingerprint. Each reopening is also a 'regression' row in ticket_events.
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
        "tickets",
        sa.Column("regression_count", sa.Integer(), server_default="0", nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_tickets_regression_count_non_negative"), "tickets", "regression_count >= 0"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_tickets_regression_count_non_negative"), "tickets", type_="check")
    op.drop_column("tickets", "regression_count")
