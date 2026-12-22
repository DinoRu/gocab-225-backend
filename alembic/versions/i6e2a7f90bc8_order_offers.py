"""seller price offers (status 'offered') linked to conversation messages

Revision ID: i6e2a7f90bc8
Revises: h5d1f6e89ab7
Create Date: 2026-12-03
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "i6e2a7f90bc8"
down_revision: Union[str, Sequence[str], None] = "h5d1f6e89ab7"
branch_labels = None
depends_on = None

OLD = "status IN ('pending','confirmed','shipped','delivered','cancelled')"
NEW = "status IN ('offered','pending','confirmed','shipped','delivered','cancelled')"


def upgrade() -> None:
    op.drop_constraint("ck_catalogue_orders_status", "catalogue_orders", type_="check")
    op.create_check_constraint("ck_catalogue_orders_status", "catalogue_orders", NEW)
    op.add_column(
        "conversation_messages",
        sa.Column("order_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_conversation_messages_order", "conversation_messages", "catalogue_orders",
        ["order_id"], ["id"], ondelete="SET NULL",
    )
    op.create_index("ix_conversation_messages_order_id", "conversation_messages", ["order_id"])


def downgrade() -> None:
    op.drop_index("ix_conversation_messages_order_id", "conversation_messages")
    op.drop_constraint("fk_conversation_messages_order", "conversation_messages", type_="foreignkey")
    op.drop_column("conversation_messages", "order_id")
    op.execute("UPDATE catalogue_orders SET status = 'cancelled' WHERE status = 'offered'")
    op.drop_constraint("ck_catalogue_orders_status", "catalogue_orders", type_="check")
    op.create_check_constraint("ck_catalogue_orders_status", "catalogue_orders", OLD)
