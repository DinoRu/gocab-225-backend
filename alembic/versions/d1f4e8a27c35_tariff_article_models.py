"""tarifs : un article monte sur plusieurs modèles, ou sur tous (pièce universelle)

Revision ID: d1f4e8a27c35
Revises: c6a2c7b90d68
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "d1f4e8a27c35"
down_revision = "c6a2c7b90d68"
branch_labels = None
depends_on = None

_UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "tariff_article_models",
        sa.Column("article_id", _UUID, sa.ForeignKey("tariff_articles.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("model_id", _UUID, sa.ForeignKey("tariff_models.id", ondelete="RESTRICT"), primary_key=True),
    )
    op.create_index("ix_tariff_article_models_model_id", "tariff_article_models", ["model_id"])
    op.execute("INSERT INTO tariff_article_models (article_id, model_id) "
               "SELECT id, model_id FROM tariff_articles WHERE model_id IS NOT NULL")
    op.drop_column("tariff_articles", "model_id")  # supprime aussi son index et sa clé étrangère


def downgrade() -> None:
    # Un seul modèle par article dans l'ancien schéma : on garde le premier. Reste NULL pour une pièce universelle.
    op.add_column("tariff_articles", sa.Column(
        "model_id", _UUID, sa.ForeignKey("tariff_models.id", ondelete="RESTRICT"), nullable=True))
    op.execute("""
        UPDATE tariff_articles a SET model_id = (
            SELECT am.model_id FROM tariff_article_models am JOIN tariff_models m ON m.id = am.model_id
            WHERE am.article_id = a.id ORDER BY m.name LIMIT 1)
    """)
    op.create_index("ix_tariff_articles_model_id", "tariff_articles", ["model_id"])
    op.drop_table("tariff_article_models")
