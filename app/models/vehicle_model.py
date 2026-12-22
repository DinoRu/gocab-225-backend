import uuid
from sqlalchemy import String, ForeignKey, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, UUIDMixin, TimestampMixin
from app.models.associations import part_vehicle_models


class VehicleModel(Base, UUIDMixin, TimestampMixin):
    __tablename__ = "vehicle_models"
    __table_args__ = (
        UniqueConstraint("brand_id", "name", name="uq_vehicle_models_brand_name"),
    )

    brand_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("vehicle_brands.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    # Photo du modèle (boutique) : vehicles/models/<photo_id>.jpg (+ _thumb.jpg) dans S3.
    photo_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), unique=True)
    # Crédit de la photo (auteur, licence) quand elle provient d'une source libre (Wikimedia Commons).
    photo_credit: Mapped[str | None] = mapped_column(String(300))
    photo_source_url: Mapped[str | None] = mapped_column(String(500))

    @property
    def photo_url(self) -> str | None:
        from app.core.config import settings
        return f"{settings.API_V1_PREFIX}/shop/media/model-photos/{self.photo_id}" if self.photo_id else None

    @property
    def thumbnail_url(self) -> str | None:
        return f"{self.photo_url}/thumbnail" if self.photo_id else None

    brand: Mapped["VehicleBrand"] = relationship(back_populates="models", lazy="selectin")
    parts: Mapped[list["Part"]] = relationship(
        secondary=part_vehicle_models,
        back_populates="vehicle_models")