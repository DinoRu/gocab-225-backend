"""messagerie : réponse à un message précis (citation, comme sur WhatsApp)

Revision ID: w0a6c1b34d02
Revises: v9f5b0a23c91
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "w0a6c1b34d02"
down_revision = "v9f5b0a23c91"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "conversation_messages",
        sa.Column(
            "reply_to_id", postgresql.UUID(as_uuid=True),
            sa.ForeignKey("conversation_messages.id", ondelete="SET NULL", name="fk_conversation_messages_reply_to"),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_constraint("fk_conversation_messages_reply_to", "conversation_messages", type_="foreignkey")
    op.drop_column("conversation_messages", "reply_to_id")
