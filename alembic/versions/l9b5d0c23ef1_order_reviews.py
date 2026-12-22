"""client reception confirmation date and order reviews

Revision ID: l9b5d0c23ef1
Revises: k8a4c9b12de0
Create Date: 2026-12-03
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "l9b5d0c23ef1"
down_revision: Union[str, Sequence[str], None] = "k8a4c9b12de0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("catalogue_orders", sa.Column("client_received_at", sa.DateTime(), nullable=True))
    # Les commandes déjà confirmées par le client : la date de livraison fait foi.
    op.execute("UPDATE catalogue_orders SET client_received_at = delivered_at WHERE received_by_client")
    op.create_table(
        "order_reviews",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("order_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("catalogue_orders.id", ondelete="CASCADE"), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("sales_clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("rating", sa.SmallInteger(), nullable=False),
        sa.Column("delivery_rating", sa.SmallInteger()),
        sa.Column("product_rating", sa.SmallInteger()),
        sa.Column("comment", sa.Text()),
        sa.Column("admin_reply", sa.Text()),
        sa.Column("replied_at", sa.DateTime()),
        sa.Column("replied_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("order_id", name="uq_order_reviews_order"),
        sa.CheckConstraint("rating BETWEEN 1 AND 5", name="ck_order_reviews_rating"),
        sa.CheckConstraint("delivery_rating IS NULL OR delivery_rating BETWEEN 1 AND 5", name="ck_order_reviews_delivery"),
        sa.CheckConstraint("product_rating IS NULL OR product_rating BETWEEN 1 AND 5", name="ck_order_reviews_product"),
    )
    op.create_index("ix_order_reviews_client_id", "order_reviews", ["client_id"])
    op.create_index("ix_order_reviews_rating", "order_reviews", ["rating"])


def downgrade() -> None:
    op.drop_index("ix_order_reviews_rating", "order_reviews")
    op.drop_index("ix_order_reviews_client_id", "order_reviews")
    op.drop_table("order_reviews")
    op.drop_column("catalogue_orders", "client_received_at")
