"""conversation messages: attached catalogue item

Revision ID: b8d4f0e23a51
Revises: a7c3e9d12f40
Create Date: 2026-12-02
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b8d4f0e23a51"
down_revision: Union[str, Sequence[str], None] = "a7c3e9d12f40"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "conversation_messages",
        sa.Column("item_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("catalogue_items.id", ondelete="SET NULL"), nullable=True),
    )
    op.create_index("ix_conversation_messages_item_id", "conversation_messages", ["item_id"])


def downgrade() -> None:
    op.drop_index("ix_conversation_messages_item_id", "conversation_messages")
    op.drop_column("conversation_messages", "item_id")
