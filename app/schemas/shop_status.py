from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, Field

StatusAction = Literal["none", "product", "cart", "chat"]


def _naive_utc(v: datetime) -> datetime:
    """Les dates sont stockées en UTC sans fuseau."""
    return v.astimezone(timezone.utc).replace(tzinfo=None) if v.tzinfo else v


UtcDate = Annotated[datetime, AfterValidator(_naive_utc)]


class StatusUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=40)
    caption: str | None = Field(default=None, max_length=300)
    action: StatusAction = "none"
    item_id: UUID | None = None
    starts_at: UtcDate | None = None      # vide : tout de suite
    ends_at: UtcDate | None = None        # vide : 24 h après le début


class StatusEvent(BaseModel):
    kind: Literal["view", "click", "share"]
