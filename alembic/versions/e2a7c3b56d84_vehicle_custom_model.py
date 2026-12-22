"""client vehicles: free-text brand/model

Revision ID: e2a7c3b56d84
Revises: d1f6b2a45c73
Create Date: 2026-12-02
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e2a7c3b56d84"
down_revision: Union[str, Sequence[str], None] = "d1f6b2a45c73"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("client_vehicles", sa.Column("custom_brand", sa.String(80), nullable=True))
    op.add_column("client_vehicles", sa.Column("custom_model", sa.String(80), nullable=True))
    op.alter_column("client_vehicles", "vehicle_model_id", nullable=True)
    op.create_check_constraint(
        "ck_client_vehicles_model_or_custom", "client_vehicles",
        "vehicle_model_id IS NOT NULL OR (custom_brand IS NOT NULL AND custom_model IS NOT NULL)",
    )


def downgrade() -> None:
    op.execute("DELETE FROM client_vehicles WHERE vehicle_model_id IS NULL")
    op.drop_constraint("ck_client_vehicles_model_or_custom", "client_vehicles", type_="check")
    op.alter_column("client_vehicles", "vehicle_model_id", nullable=False)
    op.drop_column("client_vehicles", "custom_model")
    op.drop_column("client_vehicles", "custom_brand")
