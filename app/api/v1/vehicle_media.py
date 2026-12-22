"""Photo d'un modèle de véhicule / logo d'une marque : envoi (admin) et lecture (publique)."""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, UploadFile, status
from fastapi.responses import RedirectResponse

from app.api.auth_deps import AdminOnly
from app.api.deps import SessionDep
from app.core.config import settings
from app.schemas.vehicle_brand import VehicleBrandRead
from app.schemas.vehicle_model import VehicleModelRead
from app.services.vehicle_media import VehicleMediaService

router = APIRouter(tags=["vehicle-media"])
media_router = APIRouter(prefix="/shop/media", tags=["vehicle-media"])


def get_service(session: SessionDep) -> VehicleMediaService:
    return VehicleMediaService(session)


ServiceDep = Annotated[VehicleMediaService, Depends(get_service)]
ImageFile = Annotated[UploadFile, File(description="Image (JPEG, PNG, WEBP, HEIC…)")]


@router.post("/vehicle-models/{model_id}/photo", response_model=VehicleModelRead)
async def upload_model_photo(model_id: UUID, file: ImageFile, service: ServiceDep, _u: AdminOnly):
    return await service.set_model_photo(model_id, file)


@router.delete("/vehicle-models/{model_id}/photo", response_model=VehicleModelRead)
async def delete_model_photo(model_id: UUID, service: ServiceDep, _u: AdminOnly):
    return await service.delete_model_photo(model_id)


@router.post("/vehicle-brands/{brand_id}/logo", response_model=VehicleBrandRead)
async def upload_brand_logo(brand_id: UUID, file: ImageFile, service: ServiceDep, _u: AdminOnly):
    return await service.set_brand_logo(brand_id, file)


@router.delete("/vehicle-brands/{brand_id}/logo", response_model=VehicleBrandRead)
async def delete_brand_logo(brand_id: UUID, service: ServiceDep, _u: AdminOnly):
    return await service.delete_brand_logo(brand_id)


def _redirect(location: str) -> RedirectResponse:
    max_age = 86400 if settings.S3_PUBLIC_BASE_URL else max(settings.S3_PRESIGN_EXPIRES // 2, 0)
    return RedirectResponse(location, status_code=status.HTTP_307_TEMPORARY_REDIRECT,
                            headers={"Cache-Control": f"private, max-age={max_age}"})


@media_router.get("/model-photos/{photo_id}", status_code=307, response_class=RedirectResponse)
async def get_model_photo(photo_id: UUID, service: ServiceDep):
    return _redirect(await service.model_photo_location(photo_id, thumbnail=False))


@media_router.get("/model-photos/{photo_id}/thumbnail", status_code=307, response_class=RedirectResponse)
async def get_model_thumbnail(photo_id: UUID, service: ServiceDep):
    return _redirect(await service.model_photo_location(photo_id, thumbnail=True))


@media_router.get("/brand-logos/{logo_id}", status_code=307, response_class=RedirectResponse)
async def get_brand_logo(logo_id: UUID, service: ServiceDep):
    return _redirect(await service.brand_logo_location(logo_id))
