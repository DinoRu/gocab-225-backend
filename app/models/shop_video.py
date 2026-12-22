"""Vidéos de la boutique : fil vertical plein écran, à faire défiler (app et site).

Contrairement à un statut, une vidéo n'expire pas : elle reste en ligne tant que l'équipe la publie.
`ShopVideoEvent` garde une ligne par client et par vidéo : première vue, première lecture jusqu'au
bout, j'aime, premier clic vers la pièce, premier partage.
"""
import uuid
from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin, UUIDMixin


class ShopVideo(Base, UUIDMixin, TimestampMixin):
    __tablename__ = "shop_videos"

    title: Mapped[str] = mapped_column(String(80), nullable=False)
    caption: Mapped[str | None] = mapped_column(String(500))
    media_key: Mapped[str] = mapped_column(String(200), nullable=False)
    poster_key: Mapped[str] = mapped_column(String(200), nullable=False)
    thumb_key: Mapped[str] = mapped_column(String(200), nullable=False)
    width: Mapped[int] = mapped_column(Integer, nullable=False)
    height: Mapped[int] = mapped_column(Integer, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    # Pièce présentée : fiche, prix et bouton panier dans le lecteur.
    item_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("catalogue_items.id", ondelete="SET NULL"), index=True
    )
    is_published: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    # Première mise en ligne : sert à classer le fil (les plus récentes d'abord).
    published_at: Mapped[datetime | None] = mapped_column(index=True)

    item: Mapped["CatalogueItem | None"] = relationship(lazy="raise")


class ShopVideoEvent(Base, UUIDMixin):
    __tablename__ = "shop_video_events"
    __table_args__ = (UniqueConstraint("video_id", "user_id", name="uq_shop_video_events_video_user"),)

    video_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("shop_videos.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    viewed_at: Mapped[datetime | None] = mapped_column()
    completed_at: Mapped[datetime | None] = mapped_column()
    liked_at: Mapped[datetime | None] = mapped_column()
    clicked_at: Mapped[datetime | None] = mapped_column()
    shared_at: Mapped[datetime | None] = mapped_column()
