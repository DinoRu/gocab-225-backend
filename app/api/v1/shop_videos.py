"""Vidéos de la boutique : publication (admin), fil vertical, j'aime et audience (clients)."""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import RedirectResponse
from pydantic import ValidationError

from app.api.auth_deps import AdminOnly, ShopUser, ShopVisitor
from app.api.deps import SessionDep
from app.api.v1.shop_statuses import _redirect
from app.schemas.shop_status import UtcDate
from app.schemas.shop_video import VideoEvent, VideoLike, VideoUpdate
from app.services.shop_video import ShopVideoService

router = APIRouter(prefix="/videos", tags=["shop-videos"])
shop_router = APIRouter(prefix="/shop", tags=["shop-videos"])


def get_service(session: SessionDep) -> ShopVideoService:
    return ShopVideoService(session)


ServiceDep = Annotated[ShopVideoService, Depends(get_service)]


@router.get("")
async def list_videos(service: ServiceDep, _u: AdminOnly) -> list[dict]:
    return await service.list_all()


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_video(
    service: ServiceDep,
    _u: AdminOnly,
    file: Annotated[UploadFile, File(description="Vidéo de 60 s au plus")],
    data: Annotated[str, Form(description="VideoUpdate en JSON")],
) -> dict:
    """La vidéo est convertie et compressée pour le mobile avant d'être enregistrée."""
    try:
        payload = VideoUpdate.model_validate_json(data)
    except ValidationError as exc:
        raise RequestValidationError(exc.errors(include_url=False, include_context=False)) from exc
    return await service.create(payload, file)


@router.put("/{video_id}")
async def update_video(video_id: UUID, payload: VideoUpdate, service: ServiceDep, _u: AdminOnly) -> dict:
    return await service.update(video_id, payload)


@router.delete("/{video_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_video(video_id: UUID, service: ServiceDep, _u: AdminOnly):
    await service.delete(video_id)


# --- boutique ---------------------------------------------------------------

@shop_router.get("/videos")
async def video_feed(
    service: ServiceDep,
    user: ShopVisitor,
    since: Annotated[UtcDate | None, Query(description="Rendu par la première page : fige l'ordre du fil")] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=20)] = 8,
    first: Annotated[UUID | None, Query(description="Vidéo à montrer en premier")] = None,
) -> dict:
    return await service.feed(user, since=since, offset=offset, limit=limit, first=first)


@shop_router.post("/videos/{video_id}/events", status_code=status.HTTP_204_NO_CONTENT)
async def record_event(video_id: UUID, payload: VideoEvent, service: ServiceDep, user: ShopUser):
    await service.record(video_id, user, payload.kind)


@shop_router.put("/videos/{video_id}/like")
async def like_video(video_id: UUID, payload: VideoLike, service: ServiceDep, user: ShopUser) -> dict:
    return await service.like(video_id, user, payload.liked)


# Lecture sans authentification, comme les photos du catalogue (<img>, <video>).
@shop_router.get("/media/videos/{video_id}", status_code=307, response_class=RedirectResponse)
async def video_media(video_id: UUID, service: ServiceDep):
    return _redirect(await service.media_location(video_id, "media"))


@shop_router.get("/media/videos/{video_id}/poster", status_code=307, response_class=RedirectResponse)
async def video_poster(video_id: UUID, service: ServiceDep):
    return _redirect(await service.media_location(video_id, "poster"))


@shop_router.get("/media/videos/{video_id}/thumbnail", status_code=307, response_class=RedirectResponse)
async def video_thumbnail(video_id: UUID, service: ServiceDep):
    return _redirect(await service.media_location(video_id, "thumb"))
