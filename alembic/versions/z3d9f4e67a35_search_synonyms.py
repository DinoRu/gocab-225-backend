"""recherche boutique : synonymes (mots du terrain)

Revision ID: z3d9f4e67a35
Revises: y2c8e3d56f24
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "z3d9f4e67a35"
down_revision = "y2c8e3d56f24"
branch_labels = None
depends_on = None

# Point de départ : abréviations, anglicismes et fautes courantes en Côte d'Ivoire.
SEED = [
    (["disque", "disc", "disk"], "Disques de frein"),
    (["plaquette", "plaquettes", "plaquet", "plakette", "garniture", "pads"], None),
    (["amortisseur", "amorto", "amortisseurs", "amorti", "shock"], None),
    (["retroviseur", "retro", "retros"], None),
    (["parebrise", "parbrise", "windshield"], None),
    (["essuieglace", "balai", "balais", "essuie"], None),
    (["batterie", "batt", "accu", "accumulateur"], None),
    (["courroie", "courroi", "belt", "kourroie"], None),
    (["embrayage", "ambrayage", "clutch"], None),
    (["bougie", "bougies", "spark"], None),
    (["phare", "phares", "optique"], None),
    (["silentbloc", "silentblock"], None),
    (["rotule", "rotules", "biellette"], None),
    (["radiateur", "radiateurs", "radia"], None),
    (["alternateur", "alterno", "dynamo"], None),
    (["demarreur", "demarreurs", "starter"], None),
    (["pneu", "pneus", "pneumatique", "tyre", "tire"], None),
    (["filtre", "filtres", "filter", "philtre"], None),
    (["huile", "lubrifiant"], None),
    (["roulement", "roulements", "bearing"], None),
    (["cardan", "cardans"], None),
]


def upgrade() -> None:
    now = sa.text("now()")
    table = op.create_table(
        "search_synonyms",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("words", postgresql.ARRAY(sa.String(60)), nullable=False),
        sa.Column("note", sa.String(200)),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=now),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=now),
    )
    op.create_index("ix_search_synonyms_words", "search_synonyms", ["words"], postgresql_using="gin")
    op.bulk_insert(table, [{"words": w, "note": n} for w, n in SEED])


def downgrade() -> None:
    op.drop_table("search_synonyms")
