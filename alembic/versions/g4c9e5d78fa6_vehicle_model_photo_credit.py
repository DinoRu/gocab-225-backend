"""vehicle model photo credit

Revision ID: g4c9e5d78fa6
Revises: f3b8d4c67e95
Create Date: 2026-12-03
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "g4c9e5d78fa6"
down_revision: Union[str, Sequence[str], None] = "f3b8d4c67e95"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("vehicle_models", sa.Column("photo_credit", sa.String(300), nullable=True))
    op.add_column("vehicle_models", sa.Column("photo_source_url", sa.String(500), nullable=True))


def downgrade() -> None:
    op.drop_column("vehicle_models", "photo_source_url")
    op.drop_column("vehicle_models", "photo_credit")
