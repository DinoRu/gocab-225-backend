"""Points de retrait : le client y récupère sa commande et peut y payer en espèces."""
from decimal import Decimal

from sqlalchemy import Boolean, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, TimestampMixin, UUIDMixin


class PickupPoint(Base, UUIDMixin, TimestampMixin):
    __tablename__ = "pickup_points"

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    city: Mapped[str] = mapped_column(String(80), nullable=False, server_default="Abidjan")
    area: Mapped[str | None] = mapped_column(String(120))            # commune / quartier
    address: Mapped[str | None] = mapped_column(Text)                # indications pour s'y rendre
    phone: Mapped[str | None] = mapped_column(String(30))
    opening_hours: Mapped[str | None] = mapped_column(String(200))   # ex. « Lun–Sam 8h–18h »
    latitude: Mapped[Decimal] = mapped_column(Numeric(9, 6), nullable=False)
    longitude: Mapped[Decimal] = mapped_column(Numeric(9, 6), nullable=False)
    accepts_cash: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
