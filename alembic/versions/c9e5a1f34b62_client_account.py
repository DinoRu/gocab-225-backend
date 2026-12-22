"""client account: vehicles, delivery addresses, order delivery address

Revision ID: c9e5a1f34b62
Revises: b8d4f0e23a51
Create Date: 2026-12-02
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c9e5a1f34b62"
down_revision: Union[str, Sequence[str], None] = "b8d4f0e23a51"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)


def _base_cols():
    return [
        sa.Column("id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("client_id", UUID, sa.ForeignKey("sales_clients.id", ondelete="CASCADE"), nullable=False),
    ]


def _ts_cols():
    return [
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    ]


def upgrade() -> None:
    op.create_table(
        "client_vehicles",
        *_base_cols(),
        sa.Column("vehicle_model_id", UUID, sa.ForeignKey("vehicle_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("year", sa.Integer(), nullable=True),
        sa.Column("engine", sa.String(80), nullable=True),
        sa.Column("vin", sa.String(30), nullable=True),
        sa.Column("plate", sa.String(20), nullable=True),
        sa.Column("nickname", sa.String(60), nullable=True),
        *_ts_cols(),
    )
    op.create_index("ix_client_vehicles_client_id", "client_vehicles", ["client_id"])

    op.create_table(
        "client_addresses",
        *_base_cols(),
        sa.Column("label", sa.String(60), nullable=False),
        sa.Column("recipient", sa.String(120), nullable=False),
        sa.Column("phone", sa.String(50), nullable=False),
        sa.Column("city", sa.String(80), nullable=False, server_default="Abidjan"),
        sa.Column("area", sa.String(120), nullable=False),
        sa.Column("details", sa.String(255), nullable=True),
        *_ts_cols(),
    )
    op.create_index("ix_client_addresses_client_id", "client_addresses", ["client_id"])

    op.add_column("catalogue_orders", sa.Column("delivery_address", sa.Text(), nullable=True))
    op.add_column("catalogue_orders", sa.Column("delivery_phone", sa.String(50), nullable=True))


def downgrade() -> None:
    op.drop_column("catalogue_orders", "delivery_phone")
    op.drop_column("catalogue_orders", "delivery_address")
    op.drop_table("client_addresses")
    op.drop_table("client_vehicles")
