"""messagerie : épingler, important, signaler, supprimer, transférer

Revision ID: x1b7d2c45e13
Revises: w0a6c1b34d02
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "x1b7d2c45e13"
down_revision = "w0a6c1b34d02"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    tz = sa.DateTime(timezone=True)
    op.add_column("conversation_messages", sa.Column("pinned_at", tz))
    op.add_column("conversation_messages", sa.Column(
        "pinned_by_id", UUID, sa.ForeignKey("users.id", ondelete="SET NULL", name="fk_conversation_messages_pinned_by")))
    op.add_column("conversation_messages", sa.Column("deleted_at", tz))
    op.add_column("conversation_messages", sa.Column(
        "deleted_by_id", UUID, sa.ForeignKey("users.id", ondelete="SET NULL", name="fk_conversation_messages_deleted_by")))
    op.add_column("conversation_messages", sa.Column(
        "forwarded", sa.Boolean(), nullable=False, server_default=sa.false()))

    op.create_table(
        "message_user_flags",
        sa.Column("message_id", UUID, sa.ForeignKey("conversation_messages.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("starred_at", tz),
        sa.Column("hidden_at", tz),
    )
    op.create_index("ix_message_user_flags_user", "message_user_flags", ["user_id"])

    op.create_table(
        "message_reports",
        sa.Column("id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("message_id", UUID, sa.ForeignKey("conversation_messages.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("reporter_id", UUID, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("reporter_role", sa.String(20), nullable=False),
        sa.Column("reason", sa.String(30), nullable=False),
        sa.Column("comment", sa.String(500)),
        sa.Column("created_at", tz, server_default=sa.func.now(), nullable=False),
        sa.Column("resolved_at", tz),
        sa.UniqueConstraint("message_id", "reporter_id", name="uq_message_reports_reporter"),
    )


def downgrade() -> None:
    op.drop_table("message_reports")
    op.drop_index("ix_message_user_flags_user", table_name="message_user_flags")
    op.drop_table("message_user_flags")
    op.drop_column("conversation_messages", "forwarded")
    op.drop_constraint("fk_conversation_messages_deleted_by", "conversation_messages", type_="foreignkey")
    op.drop_column("conversation_messages", "deleted_by_id")
    op.drop_column("conversation_messages", "deleted_at")
    op.drop_constraint("fk_conversation_messages_pinned_by", "conversation_messages", type_="foreignkey")
    op.drop_column("conversation_messages", "pinned_by_id")
    op.drop_column("conversation_messages", "pinned_at")
