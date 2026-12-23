"""favoris et « Prévenez-moi »

Revision ID: e2a5f9b38d46
Revises: d1f4e8a27c35
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "e2a5f9b38d46"
down_revision = "d1f4e8a27c35"
branch_labels = None
depends_on = None

_UUID = postgresql.UUID(as_uuid=True)


def _keys():
    return [
        sa.Column("user_id", _UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("item_id", _UUID, sa.ForeignKey("catalogue_items.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    ]


def upgrade() -> None:
    op.create_table("favorites", *_keys(), sa.Column("ref_price", sa.Numeric(14, 2)))
    op.create_index("ix_favorites_item_id", "favorites", ["item_id"])
    op.create_table("stock_alerts", *_keys())
    op.create_index("ix_stock_alerts_item_id", "stock_alerts", ["item_id"])


def downgrade() -> None:
    op.drop_table("stock_alerts")
    op.drop_table("favorites")
