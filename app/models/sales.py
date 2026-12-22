import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean, DateTime, String, Text, Date, Integer, Numeric, ForeignKey,
    UniqueConstraint, CheckConstraint, func
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, UUIDMixin, TimestampMixin


class SalesClient(Base, UUIDMixin, TimestampMixin):
    __tablename__ = "sales_clients"
    __table_args__ = (UniqueConstraint("name", name="uq_sales_clients_name"),)

    name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    contact_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(50), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    ncc: Mapped[str | None] = mapped_column(String(50), nullable=True)
    address: Mapped[str | None] = mapped_column(String(255), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Compte pro (garage, flotte…) : demandé par le client, validé par le vendeur → prix pro.
    pro_status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="none")
    pro_type: Mapped[str | None] = mapped_column(String(20))
    pro_company: Mapped[str | None] = mapped_column(String(160))
    pro_rccm: Mapped[str | None] = mapped_column(String(60))
    pro_city: Mapped[str | None] = mapped_column(String(80))
    pro_fleet_size: Mapped[int | None] = mapped_column(Integer)
    pro_message: Mapped[str | None] = mapped_column(Text)
    pro_admin_note: Mapped[str | None] = mapped_column(String(300))
    pro_requested_at: Mapped[datetime | None] = mapped_column()
    pro_reviewed_at: Mapped[datetime | None] = mapped_column()
    # Vérification : emplacement du local (repère + position GPS) ; justificatifs dans ProDocument.
    pro_address: Mapped[str | None] = mapped_column(String(300))
    pro_latitude: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))
    pro_longitude: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))


class SalesProduct(Base, UUIDMixin, TimestampMixin):
    __tablename__ = "sales_products"

    reference: Mapped[str | None] = mapped_column(String(100), nullable=True)
    designation: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    default_purchase_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    default_sale_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    default_unit: Mapped[str | None] = mapped_column(String(20), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class SalesOrder(Base, UUIDMixin, TimestampMixin):
    __tablename__ = "sales_orders"
    __table_args__ = (UniqueConstraint("sale_number", name="uq_sales_orders_number"),)

    sale_number: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    client_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sales_clients.id", ondelete="RESTRICT"),
        nullable=False, index=True,
    )
    sale_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    vat_applicable: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    client: Mapped["SalesClient"] = relationship(lazy="selectin")
    items: Mapped[list["SalesOrderItem"]] = relationship(
        back_populates="order", cascade="all, delete-orphan",
        lazy="selectin",
    )


class SalesOrderItem(Base, UUIDMixin):
    __tablename__ = "sales_order_items"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_sales_item_qty_positive"),
        CheckConstraint("purchase_price >= 0", name="ck_sales_item_purchase_nonneg"),
        CheckConstraint("sale_price >= 0", name="ck_sales_item_sale_nonneg"),
    )

    sales_order_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sales_orders.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    product_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sales_products.id", ondelete="SET NULL"),
        nullable=True,
    )
    designation: Mapped[str] = mapped_column(String(255), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit: Mapped[str] = mapped_column(String(20), nullable=False, default="pièce")
    purchase_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    sale_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)

    order: Mapped["SalesOrder"] = relationship(back_populates="items")
    
    
class SalesPayment(Base, UUIDMixin):
    __tablename__ = "sales_payments"
    __table_args__ = (
        UniqueConstraint("payment_number", name="uq_sales_payments_number"),
        CheckConstraint("amount > 0", name="ck_sales_payment_amount_positive"),
    )

    payment_number: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    client_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sales_clients.id", ondelete="RESTRICT"),
        nullable=False, index=True,
    )
    payment_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    method: Mapped[str | None] = mapped_column(String(50), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)

    client: Mapped["SalesClient"] = relationship(lazy="selectin")
    allocations: Mapped[list["SalesPaymentAllocation"]] = relationship(
        back_populates="payment", cascade="all, delete-orphan", lazy="selectin"
    )


class SalesPaymentAllocation(Base, UUIDMixin):
    __tablename__ = "sales_payment_allocations"
    __table_args__ = (
        UniqueConstraint("payment_id", "sales_order_id", name="uq_sales_alloc_payment_order"),
        CheckConstraint("amount > 0", name="ck_sales_alloc_amount_positive"),
    )

    payment_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sales_payments.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    sales_order_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sales_orders.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)

    payment: Mapped["SalesPayment"] = relationship(back_populates="allocations")
    
    
class SalesProforma(Base, UUIDMixin, TimestampMixin):
    __tablename__ = "sales_proformas"
    __table_args__ = (
        UniqueConstraint("proforma_number", name="uq_sales_proformas_number"),
        CheckConstraint("status IN ('en_cours','convertie')", name="ck_sales_proforma_status"),
    )

    proforma_number: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    client_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sales_clients.id", ondelete="RESTRICT"),
        nullable=False, index=True,
    )
    proforma_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    vat_applicable: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="en_cours", nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    converted_sale_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sales_orders.id", ondelete="SET NULL"),
        nullable=True,
    )

    client: Mapped["SalesClient"] = relationship(lazy="selectin")
    items: Mapped[list["SalesProformaItem"]] = relationship(
        back_populates="proforma", cascade="all, delete-orphan"
    )


class SalesProformaItem(Base, UUIDMixin):
    __tablename__ = "sales_proforma_items"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_sales_proforma_item_qty_positive"),
        CheckConstraint("sale_price >= 0", name="ck_sales_proforma_item_price_nonneg"),
    )

    proforma_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sales_proformas.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    product_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sales_products.id", ondelete="SET NULL"),
        nullable=True,
    )
    designation: Mapped[str] = mapped_column(String(255), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit: Mapped[str] = mapped_column(String(20), nullable=False, default="pièce")
    sale_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)

    proforma: Mapped["SalesProforma"] = relationship(back_populates="items")


class SalesDeliveryNote(Base, UUIDMixin):
    __tablename__ = "sales_delivery_notes"
    __table_args__ = (UniqueConstraint("delivery_number", name="uq_sales_delivery_number"),)

    delivery_number: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    sales_order_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sales_orders.id", ondelete="RESTRICT"),
        nullable=False, index=True,
    )
    client_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sales_clients.id", ondelete="RESTRICT"),
        nullable=False, index=True,
    )
    delivery_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)

    client: Mapped["SalesClient"] = relationship(lazy="selectin")
    order: Mapped["SalesOrder"] = relationship(lazy="selectin")
    items: Mapped[list["SalesDeliveryItem"]] = relationship(
        back_populates="delivery_note", cascade="all, delete-orphan", lazy="selectin"
    )


class SalesDeliveryItem(Base, UUIDMixin):
    __tablename__ = "sales_delivery_items"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_sales_delivery_item_qty_positive"),
    )

    delivery_note_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sales_delivery_notes.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    sales_order_item_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sales_order_items.id", ondelete="SET NULL"),
        nullable=True,
    )
    designation: Mapped[str] = mapped_column(String(255), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit: Mapped[str] = mapped_column(String(20), nullable=False, default="pièce")
    sale_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)

    delivery_note: Mapped["SalesDeliveryNote"] = relationship(back_populates="items")
    
    
class SalesInvoice(Base, UUIDMixin):
    __tablename__ = "sales_invoices"
    __table_args__ = (
        UniqueConstraint("invoice_number", name="uq_sales_invoices_number"),
        UniqueConstraint("sales_order_id", name="uq_sales_invoices_order"),
    )

    invoice_number: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    sales_order_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sales_orders.id", ondelete="SET NULL"),
        nullable=True, index=True,
    )
    client_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sales_clients.id", ondelete="RESTRICT"),
        nullable=False, index=True,
    )
    client_name: Mapped[str] = mapped_column(String(255), nullable=False)
    invoice_date: Mapped[date] = mapped_column(Date, nullable=False)
    vat_applicable: Mapped[bool] = mapped_column(Boolean, nullable=False)
    total_ht: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    vat_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    total_ttc: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    sale_snapshot_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)

    items: Mapped[list["SalesInvoiceItem"]] = relationship(
        back_populates="invoice", cascade="all, delete-orphan", lazy="selectin"
    )


class SalesInvoiceItem(Base, UUIDMixin):
    __tablename__ = "sales_invoice_items"

    invoice_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sales_invoices.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    designation: Mapped[str] = mapped_column(String(255), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit: Mapped[str] = mapped_column(String(20), nullable=False)
    sale_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    line_total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)

    invoice: Mapped["SalesInvoice"] = relationship(back_populates="items")


class ProDocument(Base, UUIDMixin):
    """Justificatif d'une demande de compte pro : pièce d'identité du gérant (recto / verso)
    ou photo du local / de la flotte. Fichiers PRIVÉS : servis uniquement par l'API au client
    concerné et à l'admin, jamais par une URL publique."""
    __tablename__ = "pro_documents"
    __table_args__ = (
        CheckConstraint("kind IN ('id_card', 'premises')", name="ck_pro_documents_kind"),
    )

    client_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sales_clients.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(50), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
