from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class VideoUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=80)
    caption: str | None = Field(default=None, max_length=500)
    item_id: UUID | None = None
    is_published: bool = True


class VideoEvent(BaseModel):
    kind: Literal["view", "complete", "click", "share"]


class VideoLike(BaseModel):
    liked: bool
