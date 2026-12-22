"""negotiated discount on catalogue orders + invoice messages

Revision ID: h5d1f6e89ab7
Revises: g4c9e5d78fa6
Create Date: 2026-12-03
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "h5d1f6e89ab7"
down_revision: Union[str, Sequence[str], None] = "g4c9e5d78fa6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("catalogue_order_items", sa.Column("list_unit_price", sa.Numeric(12, 2), nullable=True))
    op.add_column(
        "catalogue_orders",
        sa.Column("invoice_revision", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column("catalogue_orders", sa.Column("invoice_revised_at", sa.DateTime(), nullable=True))
    op.add_column(
        "conversation_messages",
        sa.Column("kind", sa.String(20), nullable=False, server_default="text"),
    )


def downgrade() -> None:
    op.drop_column("conversation_messages", "kind")
    op.drop_column("catalogue_orders", "invoice_revised_at")
    op.drop_column("catalogue_orders", "invoice_revision")
    op.drop_column("catalogue_order_items", "list_unit_price")
