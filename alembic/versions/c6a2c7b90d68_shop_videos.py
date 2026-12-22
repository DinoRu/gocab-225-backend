"""vidéos de la boutique (fil vertical) et leur audience

Revision ID: c6a2c7b90d68
Revises: b5f1b6a89c57
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "c6a2c7b90d68"
down_revision = "b5f1b6a89c57"
branch_labels = None
depends_on = None

_UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "shop_videos",
        sa.Column("id", _UUID, server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column("title", sa.String(80), nullable=False),
        sa.Column("caption", sa.String(500)),
        sa.Column("media_key", sa.String(200), nullable=False),
        sa.Column("poster_key", sa.String(200), nullable=False),
        sa.Column("thumb_key", sa.String(200), nullable=False),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("item_id", _UUID, sa.ForeignKey("catalogue_items.id", ondelete="SET NULL")),
        sa.Column("is_published", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("published_at", sa.DateTime()),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_shop_videos_item_id", "shop_videos", ["item_id"])
    op.create_index("ix_shop_videos_published_at", "shop_videos", ["published_at"])
    op.create_table(
        "shop_video_events",
        sa.Column("id", _UUID, server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column("video_id", _UUID, sa.ForeignKey("shop_videos.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", _UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        *[sa.Column(c, sa.DateTime()) for c in
          ("viewed_at", "completed_at", "liked_at", "clicked_at", "shared_at")],
        sa.UniqueConstraint("video_id", "user_id", name="uq_shop_video_events_video_user"),
    )
    op.create_index("ix_shop_video_events_user_id", "shop_video_events", ["user_id"])


def downgrade() -> None:
    op.drop_table("shop_video_events")
    op.drop_table("shop_videos")
