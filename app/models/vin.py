"""Table VIN propre à Kickas : ce que les VIN des véhicules identifiés nous ont appris.

Les caractères 4 à 8 d'un VIN (VDS) décrivent le modèle, mais chaque constructeur les code à sa façon
et ne publie pas ses tables. Chaque client qui identifie son véhicule (VIN + modèle choisi) apprend à
Kickas que « ce code constructeur + ce VDS » correspond à ce modèle. L'équipe valide ou rejette ces
correspondances ; les suivantes sont reconnues d'office.
"""
import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin, UUIDMixin

PATTERN_STATUSES = ("learned", "verified", "rejected")


class VinObservation(Base, TimestampMixin):
    """Un VIN dont on connaît le modèle (une voix par véhicule, la dernière connue)."""
    __tablename__ = "vin_observations"

    vin: Mapped[str] = mapped_column(String(17), primary_key=True)
    vehicle_model_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("vehicle_models.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    year: Mapped[int | None] = mapped_column(Integer)


class VinPattern(Base, UUIDMixin, TimestampMixin):
    """Code constructeur (WMI) + VDS → modèle, avec le nombre de véhicules qui l'ont montré."""
    __tablename__ = "vin_patterns"
    __table_args__ = (
        UniqueConstraint("wmi", "vds", "vehicle_model_id", name="uq_vin_patterns_code_model"),
        Index("ix_vin_patterns_code", "wmi", "vds"),
    )

    wmi: Mapped[str] = mapped_column(String(3), nullable=False)
    vds: Mapped[str] = mapped_column(String(5), nullable=False)
    vehicle_model_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("vehicle_models.id", ondelete="CASCADE"), nullable=False,
    )
    # Véhicules (VIN différents) qui ont montré cette correspondance.
    vins: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    year_min: Mapped[int | None] = mapped_column(Integer)
    year_max: Mapped[int | None] = mapped_column(Integer)
    # learned : appris des clients ; verified : validé par l'équipe ; rejected : écarté par l'équipe.
    status: Mapped[str] = mapped_column(String(10), nullable=False, server_default="learned")
    reviewed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"),
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    model: Mapped["VehicleModel"] = relationship(lazy="selectin")  # noqa: F821
