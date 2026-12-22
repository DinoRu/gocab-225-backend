"""courier (livreur) info on shop orders; unique tracking numbers

Revision ID: k8a4c9b12de0
Revises: j7f3b8a01cd9
Create Date: 2026-12-03
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "k8a4c9b12de0"
down_revision: Union[str, Sequence[str], None] = "j7f3b8a01cd9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("catalogue_orders", sa.Column("courier_name", sa.String(120), nullable=True))
    op.add_column("catalogue_orders", sa.Column("courier_phone", sa.String(30), nullable=True))
    op.add_column("catalogue_orders", sa.Column("courier_vehicle", sa.String(60), nullable=True))
    op.create_index(
        "uq_catalogue_orders_tracking_number", "catalogue_orders", ["tracking_number"],
        unique=True, postgresql_where=sa.text("tracking_number IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_catalogue_orders_tracking_number", "catalogue_orders")
    op.drop_column("catalogue_orders", "courier_vehicle")
    op.drop_column("catalogue_orders", "courier_phone")
    op.drop_column("catalogue_orders", "courier_name")
