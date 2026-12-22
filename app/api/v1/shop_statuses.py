"""Statuts de la boutique : publication (admin), bulles de l'accueil et audience (clients)."""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, UploadFile, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import RedirectResponse
from pydantic import ValidationError

from app.api.auth_deps import AdminOnly, ShopUser, ShopVisitor
from app.api.deps import SessionDep
from app.core.config import settings
from app.schemas.shop_status import StatusEvent, StatusUpdate
from app.services.shop_status import ShopStatusService

router = APIRouter(prefix="/statuses", tags=["shop-statuses"])
shop_router = APIRouter(prefix="/shop", tags=["shop-statuses"])


def get_service(session: SessionDep) -> ShopStatusService:
    return ShopStatusService(session)


ServiceDep = Annotated[ShopStatusService, Depends(get_service)]


@router.get("")
async def list_statuses(service: ServiceDep, _u: AdminOnly) -> list[dict]:
    return await service.list_all()


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_status(
    service: ServiceDep,
    _u: AdminOnly,
    file: Annotated[UploadFile, File(description="Photo, ou vidéo de 30 s au plus")],
    data: Annotated[str, Form(description="StatusUpdate en JSON")],
) -> dict:
    """Photo ou vidéo : redimensionnée et compressée pour le mobile avant d'être enregistrée."""
    try:
        payload = StatusUpdate.model_validate_json(data)
    except ValidationError as exc:
        raise RequestValidationError(exc.errors(include_url=False, include_context=False)) from exc
    return await service.create(payload, file)


@router.put("/{status_id}")
async def update_status(status_id: UUID, payload: StatusUpdate, service: ServiceDep, _u: AdminOnly) -> dict:
    return await service.update(status_id, payload)


@router.post("/{status_id}/stop")
async def stop_status(status_id: UUID, service: ServiceDep, _u: AdminOnly) -> dict:
    return await service.stop(status_id)


@router.delete("/{status_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_status(status_id: UUID, service: ServiceDep, _u: AdminOnly):
    await service.delete(status_id)


# --- boutique ---------------------------------------------------------------

@shop_router.get("/statuses")
async def active_statuses(service: ServiceDep, user: ShopVisitor) -> list[dict]:
    return await service.list_active(user)


@shop_router.post("/statuses/{status_id}/events", status_code=status.HTTP_204_NO_CONTENT)
async def record_event(status_id: UUID, payload: StatusEvent, service: ServiceDep, user: ShopUser):
    await service.record(status_id, user, payload.kind)


# Lecture sans authentification, comme les photos du catalogue (<img>, <video>).
def _redirect(location: str) -> RedirectResponse:
    max_age = 86400 if settings.S3_PUBLIC_BASE_URL else max(settings.S3_PRESIGN_EXPIRES // 2, 0)
    return RedirectResponse(location, status_code=status.HTTP_307_TEMPORARY_REDIRECT,
                            headers={"Cache-Control": f"private, max-age={max_age}"})


@shop_router.get("/media/statuses/{status_id}", status_code=307, response_class=RedirectResponse)
async def status_media(status_id: UUID, service: ServiceDep):
    return _redirect(await service.media_location(status_id, "media"))


@shop_router.get("/media/statuses/{status_id}/poster", status_code=307, response_class=RedirectResponse)
async def status_poster(status_id: UUID, service: ServiceDep):
    return _redirect(await service.media_location(status_id, "poster"))


@shop_router.get("/media/statuses/{status_id}/thumbnail", status_code=307, response_class=RedirectResponse)
async def status_thumbnail(status_id: UUID, service: ServiceDep):
    return _redirect(await service.media_location(status_id, "thumb"))
