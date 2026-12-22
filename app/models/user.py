import uuid
from datetime import datetime

from sqlalchemy import String, Boolean, CheckConstraint, DateTime, ForeignKey
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, UUIDMixin, TimestampMixin


class User(Base, UUIDMixin, TimestampMixin):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role IN ('admin','magazinier', 'centre', 'client')", name="ck_users_role"),
        CheckConstraint("role <> 'client' OR client_id IS NOT NULL", name="ck_users_client_link"),
    )

    username: Mapped[str] = mapped_column(String(50), unique=True, nullable=False, index=True)
    full_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="magazinier")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # Compte « client » (boutique) : rattaché à une fiche client du module ventes.
    client_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sales_clients.id", ondelete="RESTRICT"), index=True
    )
    # Connexion par téléphone (code SMS / WhatsApp) : numéro vérifié, format +225XXXXXXXXXX.
    phone: Mapped[str | None] = mapped_column(String(20), unique=True)
    phone_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Photo de profil : identifiant non devinable de l'image dans S3 (accounts/avatars/<id>.jpg).
    avatar_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), unique=True)

    @property
    def avatar_url(self) -> str | None:
        from app.core.config import settings
        return f"{settings.API_V1_PREFIX}/shop/media/avatars/{self.avatar_id}" if self.avatar_id else None
