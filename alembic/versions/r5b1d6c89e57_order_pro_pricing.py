"""commande passée aux prix pro ; identifiants générés par la base pour les retours

Revision ID: r5b1d6c89e57
Revises: q4a0c5b78d46
"""
import sqlalchemy as sa
from alembic import op

revision = "r5b1d6c89e57"
down_revision = "q4a0c5b78d46"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("catalogue_orders", sa.Column("pro_pricing", sa.Boolean(), nullable=False, server_default="false"))
    for table in ("order_returns", "order_return_lines"):
        op.alter_column(table, "id", server_default=sa.text("gen_random_uuid()"))


def downgrade() -> None:
    op.drop_column("catalogue_orders", "pro_pricing")
