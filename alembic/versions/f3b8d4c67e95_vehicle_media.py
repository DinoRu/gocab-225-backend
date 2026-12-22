"""vehicle model photo + brand logo

Revision ID: f3b8d4c67e95
Revises: e2a7c3b56d84
Create Date: 2026-12-02
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f3b8d4c67e95"
down_revision: Union[str, Sequence[str], None] = "e2a7c3b56d84"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.add_column("vehicle_models", sa.Column("photo_id", UUID, nullable=True))
    op.create_unique_constraint("uq_vehicle_models_photo_id", "vehicle_models", ["photo_id"])
    op.add_column("vehicle_brands", sa.Column("logo_id", UUID, nullable=True))
    op.create_unique_constraint("uq_vehicle_brands_logo_id", "vehicle_brands", ["logo_id"])


def downgrade() -> None:
    op.drop_constraint("uq_vehicle_brands_logo_id", "vehicle_brands", type_="unique")
    op.drop_column("vehicle_brands", "logo_id")
    op.drop_constraint("uq_vehicle_models_photo_id", "vehicle_models", type_="unique")
    op.drop_column("vehicle_models", "photo_id")
