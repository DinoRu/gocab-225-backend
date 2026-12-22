import uuid
from datetime import datetime

from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.user import Role  # même liste de rôles (inclut « client » pour la boutique)


class LoginInput(BaseModel):
    username: str = Field(min_length=1, max_length=50)
    password: str = Field(min_length=1)


# class Token(BaseModel):
#     access_token: str
#     token_type: str = "bearer"


class CurrentUser(BaseModel):
    """L'utilisateur tel qu'exposé après authentification. Jamais le hash."""
    id: uuid.UUID
    username: str
    full_name: str | None
    role: Role
    is_active: bool
    created_at: datetime
    avatar_url: str | None = None
    phone: str | None = None
    

class Token(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class RefreshInput(BaseModel):
    refresh_token: str

class RegisterInput(BaseModel):
    """Inscription publique d'un compte client (boutique)."""
    name: str = Field(min_length=2, max_length=200, description="Nom ou raison sociale")
    phone: str = Field(min_length=6, max_length=50)
    email: str | None = Field(default=None, max_length=255, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    username: str = Field(min_length=3, max_length=50, pattern=r"^[A-Za-z0-9._@-]+$")
    password: str = Field(min_length=8, max_length=128)


class OtpRequestInput(BaseModel):
    """Envoi d'un code de connexion au numéro indiqué."""
    phone: str = Field(min_length=8, max_length=30)
    channel: Literal["sms", "whatsapp"] = "sms"


class OtpRequestOut(BaseModel):
    phone: str
    display_phone: str
    operator: str
    channel: str
    expires_in: int
    resend_in: int
    debug_code: str | None = Field(default=None, description="DEBUG uniquement (fournisseur « console »).")


class OtpVerifyInput(BaseModel):
    phone: str = Field(min_length=8, max_length=30)
    code: str = Field(min_length=4, max_length=10)


class OtpVerifyOut(BaseModel):
    """`authenticated` : session ouverte. `profile_required` : numéro nouveau, compléter le profil."""
    status: Literal["authenticated", "profile_required"]
    access_token: str | None = None
    refresh_token: str | None = None
    token_type: str | None = None
    phone: str | None = None
    signup_token: str | None = None


class PhoneSignupInput(BaseModel):
    signup_token: str
    name: str = Field(min_length=2, max_length=120)
    kind: Literal["particulier", "mecanicien", "revendeur"]
