"""Boutique : panier et commandes des clients sur le catalogue."""
import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean, CheckConstraint, Date, ForeignKey, Integer, Numeric, SmallInteger, String, Text,
    UniqueConstraint, func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin, UUIDMixin

ORDER_STATUSES = ("pending", "confirmed", "shipped", "ready", "delivered", "cancelled")


class CartItem(Base, UUIDMixin):
    __tablename__ = "cart_items"
    __table_args__ = (
        UniqueConstraint("user_id", "item_id", name="uq_cart_items_user_item"),
        CheckConstraint("quantity > 0", name="ck_cart_items_quantity"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    item_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("catalogue_items.id", ondelete="CASCADE"), nullable=False
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), onupdate=func.now(), nullable=False
    )

    item: Mapped["CatalogueItem"] = relationship(lazy="selectin")


class CatalogueOrder(Base, UUIDMixin, TimestampMixin):
    __tablename__ = "catalogue_orders"
    __table_args__ = (
        UniqueConstraint("order_number", name="uq_catalogue_orders_number"),
        CheckConstraint(
            "status IN ('offered','pending','confirmed','shipped','ready','delivered','cancelled')",
            name="ck_catalogue_orders_status",
        ),
        CheckConstraint("fulfillment IN ('delivery','pickup')", name="ck_catalogue_orders_fulfillment"),
        CheckConstraint(
            "payment_method IS NULL OR payment_method IN ('mobile_money','cash')",
            name="ck_catalogue_orders_payment_method",
        ),
        CheckConstraint(
            "payment_status IN ('unpaid','pending','paid','refunded')", name="ck_catalogue_orders_payment_status",
        ),
    )

    order_number: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    client_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sales_clients.id", ondelete="RESTRICT"),
        nullable=False, index=True,
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="pending", index=True)
    order_date: Mapped[date] = mapped_column(Date, nullable=False, server_default=func.current_date())
    estimated_delivery_date: Mapped[date | None] = mapped_column(Date)
    vat_applicable: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    notes: Mapped[str | None] = mapped_column(Text)            # message du client
    admin_notes: Mapped[str | None] = mapped_column(Text)      # interne
    converted_sale_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sales_orders.id", ondelete="SET NULL")
    )
    # Expédition / réception
    carrier: Mapped[str | None] = mapped_column(String(100))           # transporteur
    tracking_number: Mapped[str | None] = mapped_column(String(100))   # n° de suivi, généré à l'expédition
    # Livreur chargé de la course (renseigné à l'expédition, visible par le client).
    courier_name: Mapped[str | None] = mapped_column(String(120))
    courier_phone: Mapped[str | None] = mapped_column(String(30))
    courier_vehicle: Mapped[str | None] = mapped_column(String(60))    # moto / véhicule, immatriculation
    shipped_at: Mapped[datetime | None] = mapped_column()
    delivered_at: Mapped[datetime | None] = mapped_column()
    # Passée par un compte pro : l'écart avec le prix public vient des prix par quantité.
    pro_pricing: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    received_by_client: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )  # True quand le client a confirmé lui-même la réception
    client_received_at: Mapped[datetime | None] = mapped_column()  # date de la confirmation du client
    # Livraison : copie de l'adresse choisie au moment de la commande
    delivery_address: Mapped[str | None] = mapped_column(Text)
    delivery_phone: Mapped[str | None] = mapped_column(String(50))
    # Facture client : chaque remise négociée génère une nouvelle facture (révision + 1).
    invoice_revision: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    invoice_revised_at: Mapped[datetime | None] = mapped_column()
    # Remise de la commande : livraison à l'adresse du client, ou retrait en point de retrait.
    fulfillment: Mapped[str] = mapped_column(String(20), nullable=False, server_default="delivery")
    pickup_point_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("pickup_points.id", ondelete="SET NULL"), index=True
    )
    # Paiement : Mobile Money (agrégateur), ou espèces au point de retrait ou au livreur.
    payment_method: Mapped[str | None] = mapped_column(String(20))
    # Opérateur Mobile Money choisi par le client : wave | orange.
    payment_operator: Mapped[str | None] = mapped_column(String(20))
    # Mobile Money : sans paiement à cette échéance, la commande est annulée (stock rendu).
    payment_due_at: Mapped[datetime | None] = mapped_column()
    # Retrait en point de retrait : code remis au client, à présenter au comptoir.
    pickup_code: Mapped[str | None] = mapped_column(String(8))
    ready_at: Mapped[datetime | None] = mapped_column()            # passage « prête au retrait »
    pickup_reminded_at: Mapped[datetime | None] = mapped_column()  # rappel envoyé au client
    payment_status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="unpaid", index=True)
    paid_at: Mapped[datetime | None] = mapped_column()
    paid_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))

    pickup_point: Mapped["PickupPoint | None"] = relationship(lazy="selectin")
    review: Mapped["OrderReview | None"] = relationship(
        back_populates="order", uselist=False, cascade="all, delete-orphan", lazy="selectin",
    )
    payments: Mapped[list["OrderPayment"]] = relationship(
        back_populates="order", cascade="all, delete-orphan", lazy="selectin",
        order_by="OrderPayment.created_at",
    )

    client: Mapped["SalesClient"] = relationship(lazy="selectin")
    user: Mapped["User | None"] = relationship(lazy="selectin")
    returns: Mapped[list["OrderReturn"]] = relationship(
        lazy="selectin", viewonly=True, order_by="OrderReturn.created_at",
    )
    items: Mapped[list["CatalogueOrderItem"]] = relationship(
        back_populates="order", cascade="all, delete-orphan", lazy="selectin",
        order_by="CatalogueOrderItem.designation",
    )


class CatalogueOrderItem(Base, UUIDMixin):
    __tablename__ = "catalogue_order_items"
    __table_args__ = (CheckConstraint("quantity > 0", name="ck_catalogue_order_items_quantity"),)

    order_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("catalogue_orders.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    # SET NULL : la commande garde son historique même si la fiche est supprimée.
    item_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("catalogue_items.id", ondelete="SET NULL"), index=True
    )
    reference: Mapped[str] = mapped_column(String(120), nullable=False)
    designation: Mapped[str] = mapped_column(String(255), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)      # HT, figé (après remise)
    # Prix catalogue HT avant remise négociée (NULL tant qu'aucune remise n'a été accordée).
    list_unit_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    purchase_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))           # figé
    delivery_days: Mapped[int | None] = mapped_column(SmallInteger)
    # État figé au moment de la commande (neuve / occasion / reconditionnée) et garantie.
    condition: Mapped[str | None] = mapped_column(String(20))
    condition_grade: Mapped[str | None] = mapped_column(String(1))
    warranty_days: Mapped[int | None] = mapped_column(SmallInteger)
    # Pré-commande : pièces qui manquaient en stock au moment de la commande, à commander chez
    # le fournisseur pour ce client (non réservées sur le stock en rayon).
    backorder_quantity: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="0")

    order: Mapped[CatalogueOrder] = relationship(back_populates="items")
    # Fiche d'origine (lecture seule) : photo de l'article dans les commandes.
    item: Mapped["CatalogueItem | None"] = relationship(lazy="selectin", viewonly=True)


class OrderPayment(Base, UUIDMixin):
    """Tentative de paiement d'une commande (Mobile Money via l'agrégateur, ou espèces encaissées)."""
    __tablename__ = "order_payments"
    __table_args__ = (
        UniqueConstraint("transaction_id", name="uq_order_payments_transaction"),
        CheckConstraint(
            "status IN ('pending','accepted','refused','cancelled')", name="ck_order_payments_status",
        ),
    )

    order_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("catalogue_orders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    provider: Mapped[str] = mapped_column(String(20), nullable=False)       # cinetpay | simulation | cash
    transaction_id: Mapped[str] = mapped_column(String(64), nullable=False)  # notre référence
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default="XOF")
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="pending")
    payment_url: Mapped[str | None] = mapped_column(Text)
    operator: Mapped[str | None] = mapped_column(String(60))       # ex. OM, MOMO, WAVE (selon l'agrégateur)
    operator_reference: Mapped[str | None] = mapped_column(String(120))
    message: Mapped[str | None] = mapped_column(String(300))       # dernier message de l'agrégateur
    raw: Mapped[dict | None] = mapped_column(JSONB)                # dernière réponse brute (vérification)
    recorded_by: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )                                                              # encaissement espèces : qui a encaissé
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now(), nullable=False)

    order: Mapped["CatalogueOrder"] = relationship(back_populates="payments")


class OrderReview(Base, UUIDMixin, TimestampMixin):
    """Avis du client sur une commande livrée (note du service, commentaire), et réponse du vendeur."""
    __tablename__ = "order_reviews"
    __table_args__ = (
        UniqueConstraint("order_id", name="uq_order_reviews_order"),
        CheckConstraint("rating BETWEEN 1 AND 5", name="ck_order_reviews_rating"),
        CheckConstraint("delivery_rating IS NULL OR delivery_rating BETWEEN 1 AND 5", name="ck_order_reviews_delivery"),
        CheckConstraint("product_rating IS NULL OR product_rating BETWEEN 1 AND 5", name="ck_order_reviews_product"),
    )

    order_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("catalogue_orders.id", ondelete="CASCADE"), nullable=False,
    )
    client_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sales_clients.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"),
    )
    rating: Mapped[int] = mapped_column(SmallInteger, nullable=False, index=True)   # note globale du service
    delivery_rating: Mapped[int | None] = mapped_column(SmallInteger)              # livraison / retrait
    product_rating: Mapped[int | None] = mapped_column(SmallInteger)               # pièces conformes
    comment: Mapped[str | None] = mapped_column(Text)
    admin_reply: Mapped[str | None] = mapped_column(Text)
    replied_at: Mapped[datetime | None] = mapped_column()
    replied_by: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"),
    )

    order: Mapped[CatalogueOrder] = relationship(back_populates="review", lazy="selectin")


class ProductReview(Base, UUIDMixin, TimestampMixin):
    """Avis d'un client sur une pièce qu'il a reçue (achat vérifié) : un avis par client et par pièce."""
    __tablename__ = "product_reviews"
    __table_args__ = (
        UniqueConstraint("item_id", "client_id", name="uq_product_reviews_item_client"),
        CheckConstraint("rating BETWEEN 1 AND 5", name="ck_product_reviews_rating"),
    )

    item_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("catalogue_items.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    client_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sales_clients.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"),
    )
    # Commande livrée qui prouve l'achat.
    order_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("catalogue_orders.id", ondelete="SET NULL"),
    )
    rating: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    title: Mapped[str | None] = mapped_column(String(120))
    comment: Mapped[str | None] = mapped_column(Text)
    vehicle: Mapped[str | None] = mapped_column(String(120))     # véhicule sur lequel la pièce est montée
    is_hidden: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false", index=True)
    admin_reply: Mapped[str | None] = mapped_column(Text)
    replied_at: Mapped[datetime | None] = mapped_column()

    item: Mapped["CatalogueItem"] = relationship(lazy="selectin")
    client: Mapped["SalesClient"] = relationship(lazy="selectin")
    user: Mapped["User | None"] = relationship(lazy="selectin")
    order: Mapped["CatalogueOrder | None"] = relationship(lazy="selectin")


RETURN_REASONS = ("incompatible", "defective", "wrong_item", "damaged", "other")
RETURN_STATUSES = ("requested", "approved", "rejected", "received", "resolved")


class OrderReturn(Base, UUIDMixin):
    """Demande de retour d'une commande livrée (garantie de compatibilité, pièce défectueuse…).

    Cycle : demandée → acceptée (le client rapporte la pièce) → reçue → résolue (remboursement ou
    échange) ; ou refusée. La garantie de compatibilité couvre une pièce annoncée compatible avec le
    véhicule du client qui ne lui correspond pas.
    """
    __tablename__ = "order_returns"
    __table_args__ = (
        CheckConstraint("reason IN ('incompatible','defective','wrong_item','damaged','other')", name="ck_order_returns_reason"),
        CheckConstraint("status IN ('requested','approved','rejected','received','resolved')", name="ck_order_returns_status"),
        CheckConstraint("resolution IS NULL OR resolution IN ('refund','exchange')", name="ck_order_returns_resolution"),
    )

    return_number: Mapped[str] = mapped_column(String(30), nullable=False, unique=True)
    order_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("catalogue_orders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    client_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sales_clients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    reason: Mapped[str] = mapped_column(String(20), nullable=False)
    vehicle: Mapped[str | None] = mapped_column(String(160))      # véhicule sur lequel la pièce devait aller
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="requested")
    guarantee: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    resolution: Mapped[str | None] = mapped_column(String(20))
    refund_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    restocked: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    admin_note: Mapped[str | None] = mapped_column(String(500))
    decided_at: Mapped[datetime | None] = mapped_column()
    received_at: Mapped[datetime | None] = mapped_column()
    resolved_at: Mapped[datetime | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now(), nullable=False)

    order: Mapped["CatalogueOrder"] = relationship(lazy="selectin")
    client: Mapped["SalesClient"] = relationship(lazy="selectin")
    lines: Mapped[list["OrderReturnLine"]] = relationship(
        back_populates="ret", cascade="all, delete-orphan", lazy="selectin",
    )


class OrderReturnLine(Base, UUIDMixin):
    __tablename__ = "order_return_lines"
    __table_args__ = (CheckConstraint("quantity > 0", name="ck_order_return_lines_qty"),)

    return_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("order_returns.id", ondelete="CASCADE"), nullable=False, index=True
    )
    order_item_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("catalogue_order_items.id", ondelete="CASCADE"), nullable=False
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)

    ret: Mapped[OrderReturn] = relationship(back_populates="lines")
    order_item: Mapped["CatalogueOrderItem"] = relationship(lazy="selectin")
