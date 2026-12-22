"""marketplace : état des pièces, comptes pro et prix par quantité, retours, photo dans la messagerie

Revision ID: q4a0c5b78d46
Revises: p3f9b4a67c35
Create Date: 2026-12-03
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "q4a0c5b78d46"
down_revision: Union[str, Sequence[str], None] = "p3f9b4a67c35"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # --- État de la pièce + prix pro par quantité ---------------------------------
    op.add_column("catalogue_items", sa.Column("condition", sa.String(20), nullable=False, server_default="new"))
    op.add_column("catalogue_items", sa.Column("condition_grade", sa.String(1), nullable=True))
    op.add_column("catalogue_items", sa.Column("condition_notes", sa.String(300), nullable=True))
    op.add_column("catalogue_items", sa.Column("warranty_days", sa.SmallInteger(), nullable=True))
    op.add_column("catalogue_items", sa.Column(
        "price_tiers", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")))
    op.create_check_constraint("ck_catalogue_items_condition", "catalogue_items",
                               "condition IN ('new','used','refurbished')")
    op.create_check_constraint("ck_catalogue_items_grade", "catalogue_items",
                               "condition_grade IS NULL OR condition_grade IN ('A','B','C')")
    op.create_index("ix_catalogue_items_condition", "catalogue_items", ["condition"])
    op.add_column("catalogue_order_items", sa.Column("condition", sa.String(20), nullable=True))
    op.add_column("catalogue_order_items", sa.Column("condition_grade", sa.String(1), nullable=True))
    op.add_column("catalogue_order_items", sa.Column("warranty_days", sa.SmallInteger(), nullable=True))

    # --- Compte pro (fiche client) -------------------------------------------------
    op.add_column("sales_clients", sa.Column("pro_status", sa.String(20), nullable=False, server_default="none"))
    op.add_column("sales_clients", sa.Column("pro_type", sa.String(20), nullable=True))
    op.add_column("sales_clients", sa.Column("pro_company", sa.String(160), nullable=True))
    op.add_column("sales_clients", sa.Column("pro_rccm", sa.String(60), nullable=True))
    op.add_column("sales_clients", sa.Column("pro_city", sa.String(80), nullable=True))
    op.add_column("sales_clients", sa.Column("pro_fleet_size", sa.Integer(), nullable=True))
    op.add_column("sales_clients", sa.Column("pro_message", sa.Text(), nullable=True))
    op.add_column("sales_clients", sa.Column("pro_admin_note", sa.String(300), nullable=True))
    op.add_column("sales_clients", sa.Column("pro_requested_at", sa.DateTime(), nullable=True))
    op.add_column("sales_clients", sa.Column("pro_reviewed_at", sa.DateTime(), nullable=True))
    op.create_check_constraint("ck_sales_clients_pro_status", "sales_clients",
                               "pro_status IN ('none','pending','approved','rejected')")

    # --- Retours / garantie --------------------------------------------------------
    op.create_table(
        "order_returns",
        sa.Column("id", sa.UUID(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("return_number", sa.String(30), nullable=False, unique=True),
        sa.Column("order_id", sa.UUID(), sa.ForeignKey("catalogue_orders.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("client_id", sa.UUID(), sa.ForeignKey("sales_clients.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("user_id", sa.UUID(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("reason", sa.String(20), nullable=False),
        sa.Column("vehicle", sa.String(160), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="requested"),
        sa.Column("guarantee", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("resolution", sa.String(20), nullable=True),
        sa.Column("refund_amount", sa.Numeric(12, 2), nullable=True),
        sa.Column("restocked", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("admin_note", sa.String(500), nullable=True),
        sa.Column("decided_at", sa.DateTime(), nullable=True),
        sa.Column("received_at", sa.DateTime(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("reason IN ('incompatible','defective','wrong_item','damaged','other')", name="ck_order_returns_reason"),
        sa.CheckConstraint("status IN ('requested','approved','rejected','received','resolved')", name="ck_order_returns_status"),
        sa.CheckConstraint("resolution IS NULL OR resolution IN ('refund','exchange')", name="ck_order_returns_resolution"),
    )
    op.create_table(
        "order_return_lines",
        sa.Column("id", sa.UUID(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("return_id", sa.UUID(), sa.ForeignKey("order_returns.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("order_item_id", sa.UUID(), sa.ForeignKey("catalogue_order_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.CheckConstraint("quantity > 0", name="ck_order_return_lines_qty"),
    )

    # --- Photo jointe à un message (ex. carte grise) -------------------------------
    op.add_column("conversation_messages", sa.Column("photo_key", sa.String(255), nullable=True))
    op.add_column("conversation_messages", sa.Column("photo_thumb_key", sa.String(255), nullable=True))


def downgrade() -> None:
    op.drop_column("conversation_messages", "photo_thumb_key")
    op.drop_column("conversation_messages", "photo_key")
    op.drop_table("order_return_lines")
    op.drop_table("order_returns")
    op.drop_constraint("ck_sales_clients_pro_status", "sales_clients", type_="check")
    for c in ("pro_reviewed_at", "pro_requested_at", "pro_admin_note", "pro_message", "pro_fleet_size",
              "pro_city", "pro_rccm", "pro_company", "pro_type", "pro_status"):
        op.drop_column("sales_clients", c)
    for c in ("warranty_days", "condition_grade", "condition"):
        op.drop_column("catalogue_order_items", c)
    op.drop_index("ix_catalogue_items_condition", "catalogue_items")
    op.drop_constraint("ck_catalogue_items_grade", "catalogue_items", type_="check")
    op.drop_constraint("ck_catalogue_items_condition", "catalogue_items", type_="check")
    for c in ("price_tiers", "warranty_days", "condition_notes", "condition_grade", "condition"):
        op.drop_column("catalogue_items", c)
