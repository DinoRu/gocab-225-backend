"""catalogue specs, order tracking, messaging

Revision ID: a7c3e9d12f40
Revises: 6f7fbbe440ce
Create Date: 2026-12-02
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a7c3e9d12f40"
down_revision: Union[str, Sequence[str], None] = "6f7fbbe440ce"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "catalogue_items",
        sa.Column("specs", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
    )

    op.add_column("catalogue_orders", sa.Column("carrier", sa.String(100), nullable=True))
    op.add_column("catalogue_orders", sa.Column("tracking_number", sa.String(100), nullable=True))
    op.add_column("catalogue_orders", sa.Column("shipped_at", sa.DateTime(), nullable=True))
    op.add_column("catalogue_orders", sa.Column("delivered_at", sa.DateTime(), nullable=True))
    op.add_column(
        "catalogue_orders",
        sa.Column("received_by_client", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )

    op.create_table(
        "conversations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("client_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("sales_clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("order_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("catalogue_orders.id", ondelete="CASCADE"), nullable=True),
        sa.Column("subject", sa.String(200), nullable=False),
        sa.Column("last_message_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("client_last_read_at", sa.DateTime(), nullable=True),
        sa.Column("admin_last_read_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("order_id", name="uq_conversations_order"),
    )
    op.create_index("ix_conversations_client_id", "conversations", ["client_id"])
    op.create_index("ix_conversations_last_message_at", "conversations", ["last_message_at"])

    op.create_table(
        "conversation_messages",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sender_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("sender_role", sa.String(20), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("sender_role IN ('client', 'admin')", name="ck_conversation_messages_role"),
    )
    op.create_index("ix_conversation_messages_conversation_id", "conversation_messages", ["conversation_id"])
    op.create_index("ix_conversation_messages_created_at", "conversation_messages", ["created_at"])


def downgrade() -> None:
    op.drop_table("conversation_messages")
    op.drop_table("conversations")
    for col in ("received_by_client", "delivered_at", "shipped_at", "tracking_number", "carrier"):
        op.drop_column("catalogue_orders", col)
    op.drop_column("catalogue_items", "specs")
