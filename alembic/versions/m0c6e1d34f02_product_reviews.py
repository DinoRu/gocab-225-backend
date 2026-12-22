"""product reviews (verified purchases) and rating aggregates on catalogue items

Revision ID: m0c6e1d34f02
Revises: l9b5d0c23ef1
Create Date: 2026-12-03
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "m0c6e1d34f02"
down_revision: Union[str, Sequence[str], None] = "l9b5d0c23ef1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("catalogue_items", sa.Column("rating_avg", sa.Numeric(3, 2), nullable=True))
    op.add_column("catalogue_items", sa.Column("rating_count", sa.Integer(), server_default="0", nullable=False))
    op.create_table(
        "product_reviews",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("item_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("catalogue_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("sales_clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("order_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("catalogue_orders.id", ondelete="SET NULL")),
        sa.Column("rating", sa.SmallInteger(), nullable=False),
        sa.Column("title", sa.String(120)),
        sa.Column("comment", sa.Text()),
        sa.Column("vehicle", sa.String(120)),
        sa.Column("is_hidden", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("admin_reply", sa.Text()),
        sa.Column("replied_at", sa.DateTime()),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("item_id", "client_id", name="uq_product_reviews_item_client"),
        sa.CheckConstraint("rating BETWEEN 1 AND 5", name="ck_product_reviews_rating"),
    )
    op.create_index("ix_product_reviews_item_id", "product_reviews", ["item_id"])
    op.create_index("ix_product_reviews_client_id", "product_reviews", ["client_id"])
    op.create_index("ix_product_reviews_is_hidden", "product_reviews", ["is_hidden"])


def downgrade() -> None:
    op.drop_index("ix_product_reviews_is_hidden", "product_reviews")
    op.drop_index("ix_product_reviews_client_id", "product_reviews")
    op.drop_index("ix_product_reviews_item_id", "product_reviews")
    op.drop_table("product_reviews")
    op.drop_column("catalogue_items", "rating_count")
    op.drop_column("catalogue_items", "rating_avg")
