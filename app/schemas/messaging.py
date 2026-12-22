import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

SenderRole = Literal["client", "admin"]


class ConversationCreate(BaseModel):
    """Message dans la discussion du client (éventuellement à propos d'une pièce). Sujet ignoré."""
    subject: str | None = Field(default=None, max_length=200)
    body: str = Field(min_length=1, max_length=5000)
    item_id: uuid.UUID | None = None   # fiche produit jointe au premier message


class MessageCreate(BaseModel):
    body: str = Field(min_length=1, max_length=5000)
    item_id: uuid.UUID | None = None   # fiche produit jointe
    order_id: uuid.UUID | None = None  # commande concernée (message envoyé depuis la page de la commande)
    reply_to_id: uuid.UUID | None = None  # message du même fil auquel on répond


class ReplyPreview(BaseModel):
    """Aperçu du message cité (affiché au-dessus de la réponse ; un clic y ramène)."""
    id: uuid.UUID
    sender_role: SenderRole
    sender_name: str | None
    body: str                           # tronqué
    kind: str = "text"
    photo_thumbnail_url: str | None = None
    item_designation: str | None = None


class ItemCard(BaseModel):
    id: uuid.UUID
    reference: str
    designation: str
    manufacturer: str | None
    thumbnail_url: str | None
    price_ttc: Decimal | None
    is_published: bool


class OrderRef(BaseModel):
    id: uuid.UUID
    order_number: str


class ClientRef(BaseModel):
    id: uuid.UUID
    name: str
    avatar_url: str | None = None
    phone: str | None = None   # admin : écrire au client sur WhatsApp


class OfferCard(BaseModel):
    id: uuid.UUID
    order_number: str
    status: str
    invoice_number: str
    total_ttc: Decimal
    discount: Decimal
    lines: int


class MessageRead(BaseModel):
    id: uuid.UUID
    body: str
    sender_role: SenderRole
    sender_name: str | None
    sender_avatar_url: str | None = None
    item: ItemCard | None
    kind: str = "text"                  # "invoice" : nouvelle facture ; "offer" : offre de prix
    order: OfferCard | None = None      # offre : commande proposée (statut à jour)
    context_order: OrderRef | None = None  # commande à laquelle le message se rapporte
    photo_url: str | None = None           # photo jointe (kind = "photo")
    photo_thumbnail_url: str | None = None
    reply_to: ReplyPreview | None = None   # message auquel celui-ci répond
    pinned: bool = False                   # épinglé en haut de la discussion (visible des deux côtés)
    starred: bool = False                  # marqué important par la personne qui consulte
    deleted: bool = False                  # supprimé pour tous : contenu masqué
    forwarded: bool = False                # transféré depuis une autre discussion
    can_delete: bool = False               # la personne qui consulte peut le supprimer pour tous
    reported: bool = False                 # signalé par la personne qui consulte
    reports: list["ReportInfo"] = []       # admin : signalements reçus sur ce message
    created_at: datetime


class ConversationSummary(BaseModel):
    id: uuid.UUID
    subject: str
    client: ClientRef
    order: OrderRef | None
    last_message_at: datetime
    last_message_preview: str | None
    last_sender_role: SenderRole | None
    last_item: ItemCard | None          # dernière fiche produit évoquée dans le fil
    unread_count: int
    created_at: datetime


class ReportInfo(BaseModel):
    reason: str
    reporter_role: SenderRole
    comment: str | None = None
    created_at: datetime


ReportReason = Literal["inappropriate", "scam", "harassment", "spam", "other"]


class MessageReportCreate(BaseModel):
    reason: ReportReason
    comment: str | None = Field(default=None, max_length=500)


class MessageForward(BaseModel):
    conversation_ids: list[uuid.UUID] = Field(min_length=1, max_length=5)


class ForwardResult(BaseModel):
    forwarded: int


class ConversationDetail(ConversationSummary):
    messages: list[MessageRead]
    pinned_messages: list[ReplyPreview] = []   # épinglés, le plus récent d'abord
    # Accusés de lecture (✓✓) : dernière lecture du fil par l'autre partie.
    peer_last_read_at: datetime | None = None
    # Séparateur « N messages non lus » : dernière lecture par la personne qui consulte, AVANT cette
    # ouverture (l'ouverture marque le fil lu).
    my_previous_read_at: datetime | None = None
    focus_order: OrderRef | None = None  # page d'une commande : messages limités à cette commande


class UnreadCount(BaseModel):
    unread: int


MessageRead.model_rebuild()
