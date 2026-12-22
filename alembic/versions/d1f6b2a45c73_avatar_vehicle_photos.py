"""client avatar + vehicle photos

Revision ID: d1f6b2a45c73
Revises: c9e5a1f34b62
Create Date: 2026-12-02
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d1f6b2a45c73"
down_revision: Union[str, Sequence[str], None] = "c9e5a1f34b62"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.add_column("users", sa.Column("avatar_id", UUID, nullable=True))
    op.create_unique_constraint("uq_users_avatar_id", "users", ["avatar_id"])
    op.create_table(
        "client_vehicle_photos",
        sa.Column("id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("vehicle_id", UUID, sa.ForeignKey("client_vehicles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("storage_key", sa.String(255), nullable=False),
        sa.Column("thumbnail_key", sa.String(255), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_client_vehicle_photos_vehicle_id", "client_vehicle_photos", ["vehicle_id"])


def downgrade() -> None:
    op.drop_index("ix_client_vehicle_photos_vehicle_id", table_name="client_vehicle_photos")
    op.drop_table("client_vehicle_photos")
    op.drop_constraint("uq_users_avatar_id", "users", type_="unique")
    op.drop_column("users", "avatar_id")
