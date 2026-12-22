"""Mobile Money operator chosen by the client on shop orders

Revision ID: n1d7f2e45a13
Revises: m0c6e1d34f02
Create Date: 2026-12-03
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "n1d7f2e45a13"
down_revision: Union[str, Sequence[str], None] = "m0c6e1d34f02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("catalogue_orders", sa.Column("payment_operator", sa.String(20), nullable=True))


def downgrade() -> None:
    op.drop_column("catalogue_orders", "payment_operator")
