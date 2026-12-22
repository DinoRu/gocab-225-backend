"""statuts de la boutique (photo / vidéo courte) et leur audience

Revision ID: b5f1b6a89c57
Revises: a4e0a5f78b46
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "b5f1b6a89c57"
down_revision = "a4e0a5f78b46"
branch_labels = None
depends_on = None

_UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "shop_statuses",
        sa.Column("id", _UUID, server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column("title", sa.String(40), nullable=False),
        sa.Column("caption", sa.String(300)),
        sa.Column("media_type", sa.String(10), nullable=False),
        sa.Column("media_key", sa.String(200), nullable=False),
        sa.Column("poster_key", sa.String(200), nullable=False),
        sa.Column("thumb_key", sa.String(200), nullable=False),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("duration_ms", sa.Integer()),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(10), nullable=False, server_default="none"),
        sa.Column("item_id", _UUID, sa.ForeignKey("catalogue_items.id", ondelete="SET NULL")),
        sa.Column("starts_at", sa.DateTime(), nullable=False),
        sa.Column("ends_at", sa.DateTime(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("media_type IN ('photo','video')", name="ck_shop_statuses_media_type"),
        sa.CheckConstraint("action IN ('none','product','cart','chat')", name="ck_shop_statuses_action"),
        sa.CheckConstraint("ends_at > starts_at", name="ck_shop_statuses_dates"),
    )
    op.create_index("ix_shop_statuses_item_id", "shop_statuses", ["item_id"])
    op.create_index("ix_shop_statuses_ends_at", "shop_statuses", ["ends_at"])
    op.create_table(
        "shop_status_events",
        sa.Column("id", _UUID, server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column("status_id", _UUID, sa.ForeignKey("shop_statuses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", _UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("viewed_at", sa.DateTime()),
        sa.Column("clicked_at", sa.DateTime()),
        sa.Column("shared_at", sa.DateTime()),
        sa.UniqueConstraint("status_id", "user_id", name="uq_shop_status_events_status_user"),
    )
    op.create_index("ix_shop_status_events_user_id", "shop_status_events", ["user_id"])


def downgrade() -> None:
    op.drop_table("shop_status_events")
    op.drop_table("shop_statuses")
