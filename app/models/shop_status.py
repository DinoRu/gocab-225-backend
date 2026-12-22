"""Statuts de la boutique : photo ou courte vidéo affichée en bulle sur l'accueil, puis masquée.

Un statut est visible de `starts_at` à `ends_at` (24 h par défaut). `ShopStatusEvent` garde une ligne
par client et par statut : première vue, premier clic sur le bouton, premier partage.
"""
import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin, UUIDMixin

STATUS_ACTIONS = ("none", "product", "cart", "chat")


class ShopStatus(Base, UUIDMixin, TimestampMixin):
    __tablename__ = "shop_statuses"
    __table_args__ = (
        CheckConstraint("media_type IN ('photo','video')", name="ck_shop_statuses_media_type"),
        CheckConstraint("action IN ('none','product','cart','chat')", name="ck_shop_statuses_action"),
        CheckConstraint("ends_at > starts_at", name="ck_shop_statuses_dates"),
    )

    title: Mapped[str] = mapped_column(String(40), nullable=False)          # sous la bulle
    caption: Mapped[str | None] = mapped_column(String(300))                # sur la photo / vidéo
    media_type: Mapped[str] = mapped_column(String(10), nullable=False)
    media_key: Mapped[str] = mapped_column(String(200), nullable=False)
    poster_key: Mapped[str] = mapped_column(String(200), nullable=False)    # grande image fixe
    thumb_key: Mapped[str] = mapped_column(String(200), nullable=False)     # bulle
    width: Mapped[int] = mapped_column(Integer, nullable=False)
    height: Mapped[int] = mapped_column(Integer, nullable=False)
    duration_ms: Mapped[int | None] = mapped_column(Integer)                # vidéo seulement
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    # Bouton : voir la pièce, l'ajouter au panier, ou écrire à l'équipe.
    action: Mapped[str] = mapped_column(String(10), nullable=False, server_default="none")
    item_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("catalogue_items.id", ondelete="SET NULL"), index=True
    )
    starts_at: Mapped[datetime] = mapped_column(nullable=False)
    ends_at: Mapped[datetime] = mapped_column(nullable=False, index=True)

    item: Mapped["CatalogueItem | None"] = relationship(lazy="raise")


class ShopStatusEvent(Base, UUIDMixin):
    __tablename__ = "shop_status_events"
    __table_args__ = (UniqueConstraint("status_id", "user_id", name="uq_shop_status_events_status_user"),)

    status_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("shop_statuses.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    viewed_at: Mapped[datetime | None] = mapped_column()
    clicked_at: Mapped[datetime | None] = mapped_column()
    shared_at: Mapped[datetime | None] = mapped_column()
