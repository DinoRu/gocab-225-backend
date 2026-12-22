import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

CrossRefKind = Literal["oem", "aftermarket", "equivalent"]


# --- Entrées ---------------------------------------------------------------

class FitmentInput(BaseModel):
    vehicle_model_id: uuid.UUID
    year_from: int | None = Field(default=None, ge=1950, le=2100)
    year_to: int | None = Field(default=None, ge=1950, le=2100)
    engine: str | None = Field(default=None, max_length=120)
    notes: str | None = Field(default=None, max_length=255)

    @model_validator(mode="after")
    def _years(self):
        if self.year_from and self.year_to and self.year_from > self.year_to:
            raise ValueError("year_from doit être ≤ year_to.")
        return self


class SpecItem(BaseModel):
    """Caractéristique technique : libellé + valeur (ex. « Diamètre » / « 76 mm »)."""
    label: str = Field(min_length=1, max_length=80)
    value: str = Field(min_length=1, max_length=255)


MAX_SPECS = 40


class CrossReferenceInput(BaseModel):
    brand: str = Field(min_length=1, max_length=120)
    reference: str = Field(min_length=1, max_length=120)
    kind: CrossRefKind = "equivalent"
    notes: str | None = Field(default=None, max_length=255)


Condition = Literal["new", "used", "refurbished"]
ConditionGrade = Literal["A", "B", "C"]


class PriceTier(BaseModel):
    """Prix pro HT à partir d'une quantité (comptes pro validés)."""
    min_qty: int = Field(ge=1, le=100_000)
    price: Decimal = Field(gt=0, max_digits=12, decimal_places=2)


class CatalogueItemCreate(BaseModel):
    reference: str = Field(min_length=1, max_length=120)
    designation: str = Field(min_length=1, max_length=255)
    manufacturer: str | None = Field(default=None, max_length=120)
    category: str | None = Field(default=None, max_length=120)
    description: str | None = None
    notes: str | None = None
    specs: list[SpecItem] = Field(default_factory=list, max_length=MAX_SPECS)
    price: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2,
                                  description="Prix de vente HT (FCFA). Vide = non commandable")
    purchase_price: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    stock_quantity: int = Field(default=0, ge=0)
    delivery_days: int | None = Field(default=None, ge=0, le=365, description="Délai de livraison en jours")
    is_published: bool = Field(default=False, description="Visible et commandable par les clients")
    part_id: uuid.UUID | None = None
    fitments: list[FitmentInput] = Field(default_factory=list)
    cross_references: list[CrossReferenceInput] = Field(default_factory=list)
    condition: Condition = "new"
    condition_grade: ConditionGrade | None = None
    condition_notes: str | None = Field(default=None, max_length=300)
    warranty_days: int | None = Field(default=None, ge=0, le=3650)
    price_tiers: list[PriceTier] = Field(default_factory=list, max_length=5)


class CatalogueItemUpdate(BaseModel):
    """Champs omis = inchangés. Les listes fournies remplacent intégralement l'existant."""
    reference: str | None = Field(default=None, min_length=1, max_length=120)
    designation: str | None = Field(default=None, min_length=1, max_length=255)
    manufacturer: str | None = Field(default=None, max_length=120)
    category: str | None = Field(default=None, max_length=120)
    description: str | None = None
    notes: str | None = None
    specs: list[SpecItem] | None = Field(default=None, max_length=MAX_SPECS)   # fournie = remplace tout
    price: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    purchase_price: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    stock_quantity: int | None = Field(default=None, ge=0)
    delivery_days: int | None = Field(default=None, ge=0, le=365)
    is_published: bool | None = None
    part_id: uuid.UUID | None = None
    fitments: list[FitmentInput] | None = None
    cross_references: list[CrossReferenceInput] | None = None
    condition: Condition | None = None
    condition_grade: ConditionGrade | None = None
    condition_notes: str | None = Field(default=None, max_length=300)
    warranty_days: int | None = Field(default=None, ge=0, le=3650)
    price_tiers: list[PriceTier] | None = Field(default=None, max_length=5)   # fournie = remplace tout


class PhotoFromUrl(BaseModel):
    url: str = Field(min_length=8, max_length=2048, description="Lien http(s) direct vers une image")
    caption: str | None = Field(default=None, max_length=255)


class PhotoUpdate(BaseModel):
    caption: str | None = Field(default=None, max_length=255)
    is_primary: bool | None = None
    position: int | None = Field(default=None, ge=0)


# --- Sorties ---------------------------------------------------------------

class FitmentRead(BaseModel):
    id: uuid.UUID
    vehicle_model_id: uuid.UUID
    vehicle_model_name: str
    brand_id: uuid.UUID
    brand_name: str | None
    year_from: int | None
    year_to: int | None
    engine: str | None
    notes: str | None


class CrossReferenceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    brand: str
    reference: str
    kind: CrossRefKind
    notes: str | None


class PhotoRead(BaseModel):
    id: uuid.UUID
    caption: str | None
    is_primary: bool
    position: int
    content_type: str
    width: int
    height: int
    size_bytes: int
    url: str
    thumbnail_url: str
    source: Literal["upload", "url"]
    source_url: str | None
    created_at: datetime


class LinkedPartRef(BaseModel):
    id: uuid.UUID
    reference: str
    designation: str


class CatalogueItemSummary(BaseModel):
    id: uuid.UUID
    reference: str
    designation: str
    manufacturer: str | None
    category: str | None
    brands: list[str]                     # marques de véhicules compatibles (dédoublonnées)
    fitment_count: int
    cross_reference_count: int
    is_universal: bool
    thumbnail_url: str | None
    price: Decimal | None
    stock_quantity: int
    delivery_days: int | None
    is_published: bool
    condition: str = "new"
    condition_grade: str | None = None
    updated_at: datetime


class CatalogueItemRead(BaseModel):
    id: uuid.UUID
    reference: str
    designation: str
    manufacturer: str | None
    category: str | None
    description: str | None
    notes: str | None
    part: LinkedPartRef | None
    specs: list[SpecItem]
    fitments: list[FitmentRead]
    cross_references: list[CrossReferenceRead]
    photos: list[PhotoRead]
    is_universal: bool
    price: Decimal | None
    stock_quantity: int
    delivery_days: int | None
    is_published: bool
    purchase_price: Decimal | None
    condition: str = "new"
    condition_grade: str | None = None
    condition_notes: str | None = None
    warranty_days: int | None = None
    price_tiers: list[PriceTier] = []
    created_at: datetime
    updated_at: datetime


class StockAdjust(BaseModel):
    """Ajustement de stock : soit une valeur absolue, soit un delta (+ entrée, − sortie)."""
    set_to: int | None = Field(default=None, ge=0)
    delta: int | None = None

    @model_validator(mode="after")
    def _one(self):
        if (self.set_to is None) == (self.delta is None):
            raise ValueError("Indiquer soit set_to, soit delta.")
        return self
