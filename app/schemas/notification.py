import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class NotificationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    type: str
    title: str
    body: str
    route: str | None
    data: dict
    read_at: datetime | None
    created_at: datetime


class UnreadCount(BaseModel):
    unread: int
