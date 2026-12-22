"""pré-commande : quantité commandée au fournisseur par ligne de commande

Revision ID: a4e0a5f78b46
Revises: z3d9f4e67a35
"""
import sqlalchemy as sa
from alembic import op

revision = "a4e0a5f78b46"
down_revision = "z3d9f4e67a35"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "catalogue_order_items",
        sa.Column("backorder_quantity", sa.SmallInteger(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("catalogue_order_items", "backorder_quantity")
