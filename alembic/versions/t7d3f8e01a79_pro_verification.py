"""vérification des comptes pro : emplacement du local et justificatifs

Revision ID: t7d3f8e01a79
Revises: s6c2e7d90f68
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "t7d3f8e01a79"
down_revision = "s6c2e7d90f68"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("sales_clients", sa.Column("pro_address", sa.String(300)))
    op.add_column("sales_clients", sa.Column("pro_latitude", sa.Numeric(9, 6)))
    op.add_column("sales_clients", sa.Column("pro_longitude", sa.Numeric(9, 6)))
    op.create_table(
        "pro_documents",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("sales_clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("storage_key", sa.String(255), nullable=False),
        sa.Column("content_type", sa.String(50), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("kind IN ('id_card', 'premises')", name="ck_pro_documents_kind"),
    )
    op.create_index("ix_pro_documents_client_id", "pro_documents", ["client_id"])


def downgrade() -> None:
    op.drop_index("ix_pro_documents_client_id", table_name="pro_documents")
    op.drop_table("pro_documents")
    for col in ("pro_longitude", "pro_latitude", "pro_address"):
        op.drop_column("sales_clients", col)
