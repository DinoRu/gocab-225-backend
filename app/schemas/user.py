import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator

Role = Literal["admin", "magazinier", "centre", "client"]


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=50, pattern=r"^[a-zA-Z0-9_.-]+$")
    password: str = Field(min_length=8, max_length=128)
    full_name: str | None = Field(default=None, max_length=120)
    role: Role = "magazinier"
    # Obligatoire pour le rôle « client » : la fiche client (module ventes) au nom de laquelle il commande.
    client_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _client_link(self):
        if self.role == "client" and self.client_id is None:
            raise ValueError("Un compte client doit être rattaché à une fiche client (client_id).")
        return self


class UserUpdate(BaseModel):
    full_name: str | None = Field(default=None, max_length=120)
    role: Role | None = None
    client_id: uuid.UUID | None = None


class PasswordReset(BaseModel):
    new_password: str = Field(min_length=8, max_length=128)


class UserRead(BaseModel):
    id: uuid.UUID
    username: str
    full_name: str | None
    role: Role
    client_id: uuid.UUID | None = None
    is_active: bool
    created_at: datetime
    updated_at: datetime