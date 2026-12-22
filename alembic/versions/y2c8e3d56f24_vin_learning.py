"""table VIN Kickas : VIN observés et correspondances WMI + VDS → modèle

Revision ID: y2c8e3d56f24
Revises: x1b7d2c45e13
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "y2c8e3d56f24"
down_revision = "x1b7d2c45e13"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    now = sa.text("now()")
    op.create_table(
        "vin_observations",
        sa.Column("vin", sa.String(17), primary_key=True),
        sa.Column("vehicle_model_id", UUID, sa.ForeignKey("vehicle_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("year", sa.Integer()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=now),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=now),
    )
    op.create_index("ix_vin_observations_vehicle_model_id", "vin_observations", ["vehicle_model_id"])
    op.create_table(
        "vin_patterns",
        sa.Column("id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("wmi", sa.String(3), nullable=False),
        sa.Column("vds", sa.String(5), nullable=False),
        sa.Column("vehicle_model_id", UUID, sa.ForeignKey("vehicle_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("vins", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("year_min", sa.Integer()),
        sa.Column("year_max", sa.Integer()),
        sa.Column("status", sa.String(10), nullable=False, server_default="learned"),
        sa.Column("reviewed_by_id", UUID, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=now),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=now),
        sa.UniqueConstraint("wmi", "vds", "vehicle_model_id", name="uq_vin_patterns_code_model"),
        sa.CheckConstraint("status IN ('learned', 'verified', 'rejected')", name="ck_vin_patterns_status"),
    )
    op.create_index("ix_vin_patterns_code", "vin_patterns", ["wmi", "vds"])

    # Les garages existants apprennent déjà : un VIN valide + un modèle du référentiel = une voix.
    op.execute("""
        INSERT INTO vin_observations (vin, vehicle_model_id, year)
        SELECT DISTINCT ON (v) v, vehicle_model_id, year FROM (
            SELECT translate(upper(vin), 'OIQ', '010') AS v, vehicle_model_id, year, updated_at
            FROM client_vehicles WHERE vin IS NOT NULL AND vehicle_model_id IS NOT NULL
        ) s
        WHERE v ~ '^[A-HJ-NPR-Z0-9]{17}$'
        ORDER BY v, updated_at DESC
    """)
    op.execute("""
        INSERT INTO vin_patterns (wmi, vds, vehicle_model_id, vins, year_min, year_max)
        SELECT substr(vin, 1, 3), substr(vin, 4, 5), vehicle_model_id, count(*), min(year), max(year)
        FROM vin_observations GROUP BY 1, 2, 3
    """)


def downgrade() -> None:
    op.drop_table("vin_patterns")
    op.drop_table("vin_observations")
