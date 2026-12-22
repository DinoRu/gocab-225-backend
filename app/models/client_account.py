"""Espace client de la boutique : véhicules enregistrés (« Mon garage ») et adresses de livraison.
Rattachés à la fiche client (module ventes), partagés par tous les comptes de ce client."""
import uuid
from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Integer, String, func
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin, UUIDMixin


class ClientVehicle(Base, UUIDMixin, TimestampMixin):
    __tablename__ = "client_vehicles"
    __table_args__ = (
        CheckConstraint(
            "vehicle_model_id IS NOT NULL OR (custom_brand IS NOT NULL AND custom_model IS NOT NULL)",
            name="ck_client_vehicles_model_or_custom",
        ),
    )

    client_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sales_clients.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    # Modèle du référentiel ; à défaut (marque/modèle absents de la liste), saisie libre.
    vehicle_model_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("vehicle_models.id", ondelete="CASCADE"),
    )
    custom_brand: Mapped[str | None] = mapped_column(String(80))
    custom_model: Mapped[str | None] = mapped_column(String(80))
    year: Mapped[int | None] = mapped_column(Integer)
    engine: Mapped[str | None] = mapped_column(String(80))      # motorisation
    vin: Mapped[str | None] = mapped_column(String(30))         # n° de châssis
    plate: Mapped[str | None] = mapped_column(String(20))       # immatriculation
    nickname: Mapped[str | None] = mapped_column(String(60))    # « Taxi 1 », « Voiture perso »…
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")

    model: Mapped["VehicleModel | None"] = relationship(lazy="selectin")
    photos: Mapped[list["ClientVehiclePhoto"]] = relationship(
        lazy="selectin", cascade="all, delete-orphan", passive_deletes=True,
        order_by="ClientVehiclePhoto.position",
    )


class ClientVehiclePhoto(Base, UUIDMixin):
    """Photos (facultatives) d'un véhicule du garage client, stockées dans S3."""
    __tablename__ = "client_vehicle_photos"

    vehicle_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("client_vehicles.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    storage_key: Mapped[str] = mapped_column(String(255), nullable=False)
    thumbnail_key: Mapped[str] = mapped_column(String(255), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    created_at: Mapped["datetime"] = mapped_column(DateTime, nullable=False, server_default=func.now())


class ClientAddress(Base, UUIDMixin, TimestampMixin):
    __tablename__ = "client_addresses"

    client_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sales_clients.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    label: Mapped[str] = mapped_column(String(60), nullable=False)          # « Garage », « Domicile »
    recipient: Mapped[str] = mapped_column(String(120), nullable=False)     # personne à livrer
    phone: Mapped[str] = mapped_column(String(50), nullable=False)
    city: Mapped[str] = mapped_column(String(80), nullable=False, server_default="Abidjan")
    area: Mapped[str] = mapped_column(String(120), nullable=False)          # commune / quartier
    details: Mapped[str | None] = mapped_column(String(255))                # rue, repère…
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
