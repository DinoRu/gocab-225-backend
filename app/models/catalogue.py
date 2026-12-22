"""Module Catalogue : fiches pièces de référence (indépendantes du stock).

- CatalogueItem          : la fiche (référence, désignation, fabricant, catégorie…)
- CatalogueFitment       : compatibilité avec un modèle de véhicule (+ années, motorisation)
- CatalogueCrossReference: références équivalentes (OEM, autres fabricants)
- CataloguePhoto         : photos (fichiers dans un bucket S3, métadonnées en base)
"""
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean, CheckConstraint, ForeignKey, Integer, Numeric, SmallInteger,
    String, Text, UniqueConstraint, func, text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin, UUIDMixin


class CatalogueItem(Base, UUIDMixin, TimestampMixin):
    __tablename__ = "catalogue_items"
    __table_args__ = (
        CheckConstraint("stock_quantity >= 0", name="ck_catalogue_items_stock"),
        CheckConstraint("price IS NULL OR price >= 0", name="ck_catalogue_items_price"),
        CheckConstraint("delivery_days IS NULL OR delivery_days >= 0", name="ck_catalogue_items_delay"),
        CheckConstraint("condition IN ('new','used','refurbished')", name="ck_catalogue_items_condition"),
        CheckConstraint("condition_grade IS NULL OR condition_grade IN ('A','B','C')", name="ck_catalogue_items_grade"),
    )

    reference: Mapped[str] = mapped_column(String(120), unique=True, nullable=False, index=True)
    designation: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    # Fabricant de la pièce (Bosch, Valeo, origine constructeur…) — pas la marque du véhicule.
    manufacturer: Mapped[str | None] = mapped_column(String(120), index=True)
    category: Mapped[str | None] = mapped_column(String(120), index=True)
    description: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    # Caractéristiques techniques affichées aux clients : [{"label": "Diamètre", "value": "76 mm"}, …]
    specs: Mapped[list[dict]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )

    # --- Vente aux clients (boutique) ---
    price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))            # prix de vente HT (FCFA)
    purchase_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))   # prix d'achat, visible admin seul
    stock_quantity: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    delivery_days: Mapped[int | None] = mapped_column(SmallInteger)          # délai de livraison (jours)
    is_published: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false", index=True
    )  # visible par les clients
    # État : neuve, occasion (casse) ou reconditionnée ; pour l'occasion, une note A/B/C
    # (très bon / bon / correct) et un descriptif (véhicule d'origine, kilométrage, défauts…).
    condition: Mapped[str] = mapped_column(String(20), nullable=False, server_default="new", index=True)
    condition_grade: Mapped[str | None] = mapped_column(String(1))
    condition_notes: Mapped[str | None] = mapped_column(String(300))
    warranty_days: Mapped[int | None] = mapped_column(SmallInteger)   # garantie de fonctionnement
    # Prix pro par quantité (HT), réservés aux comptes pro validés : [{"min_qty": 5, "price": "8500"}, …]
    price_tiers: Mapped[list[dict]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    # Avis clients (achats vérifiés) : moyenne et nombre d'avis visibles, recalculés à chaque avis.
    rating_avg: Mapped[Decimal | None] = mapped_column(Numeric(3, 2))
    rating_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")

    # Lien optionnel vers la pièce équivalente du stock (module achats).
    part_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("parts.id", ondelete="SET NULL"), index=True
    )

    part: Mapped["Part | None"] = relationship(lazy="selectin")
    fitments: Mapped[list["CatalogueFitment"]] = relationship(
        back_populates="item", cascade="all, delete-orphan", lazy="selectin",
    )
    cross_references: Mapped[list["CatalogueCrossReference"]] = relationship(
        back_populates="item", cascade="all, delete-orphan", lazy="selectin",
        order_by=lambda: [CatalogueCrossReference.brand, CatalogueCrossReference.reference],
    )
    photos: Mapped[list["CataloguePhoto"]] = relationship(
        back_populates="item", cascade="all, delete-orphan", lazy="selectin",
        order_by=lambda: [
            CataloguePhoto.is_primary.desc(), CataloguePhoto.position, CataloguePhoto.created_at
        ],
    )


class CatalogueFitment(Base, UUIDMixin):
    __tablename__ = "catalogue_fitments"
    __table_args__ = (
        UniqueConstraint("item_id", "vehicle_model_id", name="uq_catalogue_fitments_item_model"),
        CheckConstraint(
            "year_from IS NULL OR year_to IS NULL OR year_from <= year_to",
            name="ck_catalogue_fitments_years",
        ),
    )

    item_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("catalogue_items.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    vehicle_model_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("vehicle_models.id", ondelete="RESTRICT"),
        nullable=False, index=True,
    )
    year_from: Mapped[int | None] = mapped_column(SmallInteger)
    year_to: Mapped[int | None] = mapped_column(SmallInteger)
    engine: Mapped[str | None] = mapped_column(String(120))   # ex. « 1.5T essence »
    notes: Mapped[str | None] = mapped_column(String(255))

    item: Mapped[CatalogueItem] = relationship(back_populates="fitments")
    vehicle_model: Mapped["VehicleModel"] = relationship(lazy="selectin")


class CatalogueCrossReference(Base, UUIDMixin):
    __tablename__ = "catalogue_cross_references"
    __table_args__ = (
        UniqueConstraint("item_id", "brand", "reference", name="uq_catalogue_xref_item_brand_ref"),
        CheckConstraint(
            "kind IN ('oem', 'aftermarket', 'equivalent')", name="ck_catalogue_xref_kind"
        ),
    )

    item_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("catalogue_items.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    brand: Mapped[str] = mapped_column(String(120), nullable=False)        # ex. « Toyota », « Bosch »
    reference: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False, server_default="equivalent")
    notes: Mapped[str | None] = mapped_column(String(255))

    item: Mapped[CatalogueItem] = relationship(back_populates="cross_references")


class CataloguePhoto(Base, UUIDMixin):
    __tablename__ = "catalogue_photos"
    __table_args__ = (
        CheckConstraint("source IN ('upload', 'url')", name="ck_catalogue_photos_source"),
    )

    item_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("catalogue_items.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    caption: Mapped[str | None] = mapped_column(String(255))
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    position: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    content_type: Mapped[str] = mapped_column(String(50), nullable=False)
    width: Mapped[int] = mapped_column(Integer, nullable=False)
    height: Mapped[int] = mapped_column(Integer, nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    # Fichiers dans le bucket S3 (image redimensionnée + miniature)
    storage_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    thumbnail_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    # Provenance : envoi depuis la galerie / l'appareil, ou import depuis un lien en ligne
    source: Mapped[str] = mapped_column(String(10), nullable=False, server_default="upload")
    source_url: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)

    item: Mapped[CatalogueItem] = relationship(back_populates="photos")
