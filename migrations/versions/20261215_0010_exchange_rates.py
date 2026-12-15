"""exchange rates and the base amount of an expense

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-15 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | Sequence[str] | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "exchange_rates",
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("rate_to_uah", sa.Numeric(precision=18, scale=8), nullable=False),
        sa.PrimaryKeyConstraint("day", "currency", name=op.f("pk_exchange_rates")),
    )
    op.add_column(
        "expenses", sa.Column("amount_base", sa.Numeric(precision=12, scale=2), nullable=True)
    )
    # Expenses in the user's own currency need no rate; the rest wait for the first rates
    op.execute(
        "UPDATE expenses SET amount_base = amount FROM users "
        "WHERE users.id = expenses.user_id AND users.default_currency = expenses.currency"
    )


def downgrade() -> None:
    op.drop_column("expenses", "amount_base")
    op.drop_table("exchange_rates")
