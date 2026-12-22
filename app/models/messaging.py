"""Messagerie client ↔ vendeur.

- Conversation : LA discussion d'un client avec le vendeur (une seule par fiche client).
- ConversationMessage : un message, écrit par le client ou par l'équipe (admin). Il peut porter
  sa commande (`order_id` : suivi, facture, offre…) et/ou une fiche produit (`item_id`), et
  répondre à un message précis du fil (`reply_to_id`).
Les dates de dernière lecture de chaque côté servent au calcul des non-lus.
"""
import uuid
from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, String, Text, UniqueConstraint, false, func
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin, UUIDMixin


class Conversation(Base, UUIDMixin, TimestampMixin):
    __tablename__ = "conversations"
    __table_args__ = (UniqueConstraint("client_id", name="uq_conversations_client"),)

    client_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sales_clients.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    subject: Mapped[str] = mapped_column(String(200), nullable=False)
    last_message_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), nullable=False, index=True
    )
    client_last_read_at: Mapped[datetime | None] = mapped_column()
    admin_last_read_at: Mapped[datetime | None] = mapped_column()

    client: Mapped["SalesClient"] = relationship(lazy="selectin")
    messages: Mapped[list["ConversationMessage"]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan", lazy="noload",
        order_by="ConversationMessage.created_at",
    )


class ConversationMessage(Base, UUIDMixin):
    __tablename__ = "conversation_messages"
    __table_args__ = (
        CheckConstraint("sender_role IN ('client', 'admin')", name="ck_conversation_messages_role"),
    )

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    sender_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"),
    )
    sender_role: Mapped[str] = mapped_column(String(20), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    # Fiche produit jointe (carte produit affichée dans la conversation, comme sur une marketplace).
    item_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("catalogue_items.id", ondelete="SET NULL"),
    )
    # "text" (message saisi), "invoice" (nouvelle facture après une remise sur une commande)
    # ou "offer" (offre de prix du vendeur, liée à `order_id`, que le client accepte ou refuse).
    kind: Mapped[str] = mapped_column(String(20), nullable=False, server_default="text")
    order_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("catalogue_orders.id", ondelete="SET NULL"),
    )
    # Photo jointe (ex. carte grise pour identifier la pièce) : fichiers dans le bucket S3.
    photo_key: Mapped[str | None] = mapped_column(String(255))
    photo_thumb_key: Mapped[str | None] = mapped_column(String(255))
    # Réponse à un message précis du même fil (citation affichée au-dessus, comme sur WhatsApp).
    reply_to_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("conversation_messages.id", ondelete="SET NULL"),
    )
    # Épinglé en haut de la discussion (visible des deux côtés, 3 au plus).
    pinned_at: Mapped[datetime | None] = mapped_column()
    pinned_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"),
    )
    # Supprimé pour tous par son auteur : le fil affiche « Message supprimé » (contenu conservé en base).
    deleted_at: Mapped[datetime | None] = mapped_column()
    deleted_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"),
    )
    forwarded: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False, index=True)

    conversation: Mapped[Conversation] = relationship(back_populates="messages")
    sender: Mapped["User | None"] = relationship(lazy="selectin", foreign_keys=[sender_id])
    item: Mapped["CatalogueItem | None"] = relationship(lazy="selectin")
    order: Mapped["CatalogueOrder | None"] = relationship(lazy="selectin")
    reply_to: Mapped["ConversationMessage | None"] = relationship(
        remote_side="ConversationMessage.id", lazy="selectin", join_depth=1,
    )


class MessageUserFlag(Base):
    """Marques personnelles d'un message : important (étoile) et masqué (« supprimer pour moi »)."""
    __tablename__ = "message_user_flags"

    message_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("conversation_messages.id", ondelete="CASCADE"), primary_key=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True,
    )
    starred_at: Mapped[datetime | None] = mapped_column()
    hidden_at: Mapped[datetime | None] = mapped_column()


class MessageReport(Base, UUIDMixin):
    """Signalement d'un message (contenu inapproprié, arnaque…), examiné par l'équipe."""
    __tablename__ = "message_reports"
    __table_args__ = (UniqueConstraint("message_id", "reporter_id", name="uq_message_reports_reporter"),)

    message_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("conversation_messages.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    reporter_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"),
    )
    reporter_role: Mapped[str] = mapped_column(String(20), nullable=False)
    reason: Mapped[str] = mapped_column(String(30), nullable=False)
    comment: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column()
