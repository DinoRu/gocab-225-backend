"""connexion par téléphone : numéro vérifié des comptes et codes à usage unique

Revision ID: v9f5b0a23c91
Revises: u8e4a9f12b80
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "v9f5b0a23c91"
down_revision = "u8e4a9f12b80"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("phone", sa.String(20), nullable=True))
    op.add_column("users", sa.Column("phone_verified_at", sa.DateTime(timezone=True), nullable=True))
    op.create_unique_constraint("uq_users_phone", "users", ["phone"])
    op.create_table(
        "phone_otps",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("phone", sa.String(20), nullable=False),
        sa.Column("code_hash", sa.String(64), nullable=False),
        sa.Column("channel", sa.String(10), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("ip", sa.String(64)),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_phone_otps_phone_created", "phone_otps", ["phone", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_phone_otps_phone_created", table_name="phone_otps")
    op.drop_table("phone_otps")
    op.drop_constraint("uq_users_phone", "users", type_="unique")
    op.drop_column("users", "phone_verified_at")
    op.drop_column("users", "phone")
