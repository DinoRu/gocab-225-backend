"""pickup flow (ready status, pickup code) and Mobile Money payment deadline

Revision ID: o2e8a3f56b24
Revises: n1d7f2e45a13
Create Date: 2026-12-03
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "o2e8a3f56b24"
down_revision: Union[str, Sequence[str], None] = "n1d7f2e45a13"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_catalogue_orders_status", "catalogue_orders", type_="check")
    op.create_check_constraint(
        "ck_catalogue_orders_status", "catalogue_orders",
        "status IN ('offered','pending','confirmed','shipped','ready','delivered','cancelled')",
    )
    op.add_column("catalogue_orders", sa.Column("payment_due_at", sa.DateTime(), nullable=True))
    op.add_column("catalogue_orders", sa.Column("pickup_code", sa.String(8), nullable=True))
    op.add_column("catalogue_orders", sa.Column("ready_at", sa.DateTime(), nullable=True))
    op.add_column("catalogue_orders", sa.Column("pickup_reminded_at", sa.DateTime(), nullable=True))
    op.create_index(
        "uq_catalogue_orders_pickup_code", "catalogue_orders", ["pickup_code"],
        unique=True, postgresql_where=sa.text("pickup_code IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_catalogue_orders_pickup_code", "catalogue_orders")
    op.drop_column("catalogue_orders", "pickup_reminded_at")
    op.drop_column("catalogue_orders", "ready_at")
    op.drop_column("catalogue_orders", "pickup_code")
    op.drop_column("catalogue_orders", "payment_due_at")
    op.execute("UPDATE catalogue_orders SET status = 'delivered' WHERE status = 'ready'")
    op.drop_constraint("ck_catalogue_orders_status", "catalogue_orders", type_="check")
    op.create_check_constraint(
        "ck_catalogue_orders_status", "catalogue_orders",
        "status IN ('offered','pending','confirmed','shipped','delivered','cancelled')",
    )
