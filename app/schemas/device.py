"""Appareils mobiles (jetons push) et notifications envoyées."""
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class DeviceRegister(BaseModel):
    token: str = Field(min_length=20, max_length=512, description="Jeton FCM renvoyé par firebase_messaging.getToken()")
    platform: Literal["android", "ios", "web"]
    app_version: str | None = Field(default=None, max_length=40, examples=["1.0.0+12"])
    device_name: str | None = Field(default=None, max_length=120, examples=["Samsung Galaxy A14"])


class DeviceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    platform: str
    app_version: str | None
    device_name: str | None
    last_seen_at: datetime
    created_at: datetime


class PushTestResult(BaseModel):
    devices: int = Field(description="Appareils de l'utilisateur ciblés")
    sent: int = Field(description="Notifications acceptées par FCM (ou simulées en mode journal)")
    mode: Literal["fcm", "log"] = Field(description="fcm : envoi réel ; log : FCM non configuré, envoi simulé")


class PushOutboxEntry(BaseModel):
    """Notification simulée (mode journal, DEBUG uniquement) : ce que le téléphone aurait reçu."""
    at: datetime
    user_id: UUID
    platform: str
    token_tail: str
    title: str
    body: str
    data: dict[str, str]
    badge: int | None
