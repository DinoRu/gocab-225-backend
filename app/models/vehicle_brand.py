import uuid

from app.database.base import TimestampMixin, Base, UUIDMixin
from sqlalchemy import String
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship


class VehicleBrand(Base, TimestampMixin, UUIDMixin):
    __tablename__ = "vehicle_brands"
    
    
    name: Mapped[str] = mapped_column(
        String(120), unique=True, nullable=True, index=True 
    )
    
    # Logo (facultatif) : vehicles/brands/<logo_id>.jpg dans S3.
    logo_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), unique=True)

    @property
    def logo_url(self) -> str | None:
        from app.core.config import settings
        return f"{settings.API_V1_PREFIX}/shop/media/brand-logos/{self.logo_id}" if self.logo_id else None

    models: Mapped[list["VehicleModel"]] = relationship(
        back_populates="brand", cascade="all, delete-orphan"
    )