"""pickup points, order fulfillment and payments (mobile money / cash)

Revision ID: j7f3b8a01cd9
Revises: i6e2a7f90bc8
Create Date: 2026-12-03
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "j7f3b8a01cd9"
down_revision: Union[str, Sequence[str], None] = "i6e2a7f90bc8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "pickup_points",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("city", sa.String(80), nullable=False, server_default="Abidjan"),
        sa.Column("area", sa.String(120)),
        sa.Column("address", sa.Text()),
        sa.Column("phone", sa.String(30)),
        sa.Column("opening_hours", sa.String(200)),
        sa.Column("latitude", sa.Numeric(9, 6), nullable=False),
        sa.Column("longitude", sa.Numeric(9, 6), nullable=False),
        sa.Column("accepts_cash", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.add_column("catalogue_orders", sa.Column("fulfillment", sa.String(20), nullable=False, server_default="delivery"))
    op.add_column("catalogue_orders", sa.Column("pickup_point_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key(
        "fk_catalogue_orders_pickup_point", "catalogue_orders", "pickup_points",
        ["pickup_point_id"], ["id"], ondelete="SET NULL",
    )
    op.create_index("ix_catalogue_orders_pickup_point_id", "catalogue_orders", ["pickup_point_id"])
    op.add_column("catalogue_orders", sa.Column("payment_method", sa.String(20), nullable=True))
    op.add_column("catalogue_orders", sa.Column("payment_status", sa.String(20), nullable=False, server_default="unpaid"))
    op.add_column("catalogue_orders", sa.Column("paid_at", sa.DateTime(), nullable=True))
    op.add_column("catalogue_orders", sa.Column("paid_amount", sa.Numeric(12, 2), nullable=True))
    op.create_index("ix_catalogue_orders_payment_status", "catalogue_orders", ["payment_status"])
    op.create_check_constraint("ck_catalogue_orders_fulfillment", "catalogue_orders", "fulfillment IN ('delivery','pickup')")
    op.create_check_constraint(
        "ck_catalogue_orders_payment_method", "catalogue_orders",
        "payment_method IS NULL OR payment_method IN ('mobile_money','cash')",
    )
    op.create_check_constraint(
        "ck_catalogue_orders_payment_status", "catalogue_orders",
        "payment_status IN ('unpaid','pending','paid','refunded')",
    )
    op.create_table(
        "order_payments",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("order_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("catalogue_orders.id", ondelete="CASCADE"), nullable=False),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("transaction_id", sa.String(64), nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False, server_default="XOF"),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("payment_url", sa.Text()),
        sa.Column("operator", sa.String(60)),
        sa.Column("operator_reference", sa.String(120)),
        sa.Column("message", sa.String(300)),
        sa.Column("raw", postgresql.JSONB()),
        sa.Column("recorded_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("transaction_id", name="uq_order_payments_transaction"),
        sa.CheckConstraint("status IN ('pending','accepted','refused','cancelled')", name="ck_order_payments_status"),
    )
    op.create_index("ix_order_payments_order_id", "order_payments", ["order_id"])


def downgrade() -> None:
    op.drop_index("ix_order_payments_order_id", "order_payments")
    op.drop_table("order_payments")
    for ck in ("ck_catalogue_orders_payment_status", "ck_catalogue_orders_payment_method", "ck_catalogue_orders_fulfillment"):
        op.drop_constraint(ck, "catalogue_orders", type_="check")
    op.drop_index("ix_catalogue_orders_payment_status", "catalogue_orders")
    for col in ("paid_amount", "paid_at", "payment_status", "payment_method"):
        op.drop_column("catalogue_orders", col)
    op.drop_index("ix_catalogue_orders_pickup_point_id", "catalogue_orders")
    op.drop_constraint("fk_catalogue_orders_pickup_point", "catalogue_orders", type_="foreignkey")
    op.drop_column("catalogue_orders", "pickup_point_id")
    op.drop_column("catalogue_orders", "fulfillment")
    op.drop_table("pickup_points")
