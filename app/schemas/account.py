import uuid
from datetime import datetime
from decimal import Decimal

from typing import Literal

from pydantic import BaseModel, Field

_EMAIL = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


class ProfileClient(BaseModel):
    id: uuid.UUID
    name: str
    contact_name: str | None
    phone: str | None
    email: str | None
    address: str | None
    ncc: str | None


class ProfileStats(BaseModel):
    orders_total: int
    orders_in_progress: int
    orders_delivered: int
    total_spent: Decimal          # TTC, hors commandes annulées
    unread_messages: int
    vehicles: int
    addresses: int
    last_order_at: datetime | None


class ProfileRead(BaseModel):
    id: uuid.UUID
    username: str
    full_name: str | None
    avatar_url: str | None
    member_since: datetime
    client: ProfileClient
    stats: ProfileStats
    pro: dict | None = None


class ProRequest(BaseModel):
    type: Literal["garage", "fleet_vtc", "fleet_taxi", "company", "reseller"]
    company: str = Field(min_length=2, max_length=160)
    rccm: str | None = Field(default=None, max_length=60)
    city: str | None = Field(default=None, max_length=80)
    fleet_size: int | None = Field(default=None, ge=1, le=10000)
    message: str | None = Field(default=None, max_length=1000)
    # Vérification : emplacement du local.
    address: str | None = Field(default=None, max_length=300, description="Quartier, rue, repère")
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)


class ProfileUpdate(BaseModel):
    full_name: str | None = Field(default=None, max_length=120)
    company_name: str | None = Field(default=None, min_length=2, max_length=200)  # nom de la fiche
    contact_name: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, min_length=6, max_length=50)
    email: str | None = Field(default=None, max_length=255)
    ncc: str | None = Field(default=None, max_length=50)
    address: str | None = Field(default=None, max_length=255)


class AccountDeletion(BaseModel):
    password: str = Field(min_length=1)


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1)
    new_password: str = Field(min_length=8, max_length=128)


class VehicleInput(BaseModel):
    # Soit un modèle du référentiel, soit marque + modèle en saisie libre.
    vehicle_model_id: uuid.UUID | None = None
    custom_brand: str | None = Field(default=None, max_length=80)
    custom_model: str | None = Field(default=None, max_length=80)
    year: int | None = Field(default=None, ge=1950, le=2100)
    engine: str | None = Field(default=None, max_length=80)
    vin: str | None = Field(default=None, max_length=30)
    plate: str | None = Field(default=None, max_length=20)
    nickname: str | None = Field(default=None, max_length=60)
    is_default: bool = False


class VehiclePhotoRead(BaseModel):
    id: uuid.UUID
    url: str
    thumbnail_url: str


class VehicleRead(BaseModel):
    id: uuid.UUID
    vehicle_model_id: uuid.UUID | None
    model_name: str
    brand_id: uuid.UUID | None
    brand_name: str | None
    is_custom: bool              # marque/modèle saisis librement (hors référentiel)
    year: int | None
    engine: str | None
    vin: str | None
    plate: str | None
    nickname: str | None
    is_default: bool
    created_at: datetime
    photos: list[VehiclePhotoRead] = []


class AddressInput(BaseModel):
    label: str = Field(min_length=1, max_length=60)
    recipient: str = Field(min_length=2, max_length=120)
    phone: str = Field(min_length=6, max_length=50)
    city: str = Field(default="Abidjan", min_length=2, max_length=80)
    area: str = Field(min_length=2, max_length=120)
    details: str | None = Field(default=None, max_length=255)
    is_default: bool = False


class AddressRead(AddressInput):
    id: uuid.UUID
    created_at: datetime
