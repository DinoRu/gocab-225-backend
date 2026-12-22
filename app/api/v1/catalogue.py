from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from fastapi.responses import RedirectResponse

from app.api.auth_deps import AdminOnly
from app.api.deps import SessionDep
from app.core.config import settings
from app.core.pagination import PaginationDep
from app.schemas.catalogue import (
    CatalogueItemCreate, CatalogueItemRead, CatalogueItemSummary, CatalogueItemUpdate,
    PhotoFromUrl, PhotoRead, PhotoUpdate, StockAdjust,
)
from app.schemas.common import Page, to_page
from app.services.catalogue import CatalogueService

router = APIRouter(prefix="/catalogue", tags=["catalogue"])


def get_service(session: SessionDep) -> CatalogueService:
    return CatalogueService(session)


ServiceDep = Annotated[CatalogueService, Depends(get_service)]


# --- Fiches -----------------------------------------------------------------

@router.get("", response_model=Page[CatalogueItemSummary])
async def list_catalogue(
    service: ServiceDep,
    pagination: PaginationDep,
    _user: AdminOnly,
    search: Annotated[str | None, Query(max_length=255, description="Réf., réf. équivalente, désignation, fabricant")] = None,
    brand_id: Annotated[UUID | None, Query()] = None,
    vehicle_model_id: Annotated[UUID | None, Query()] = None,
    year: Annotated[int | None, Query(ge=1950, le=2100)] = None,
    category: Annotated[str | None, Query(max_length=120)] = None,
    manufacturer: Annotated[str | None, Query(max_length=120)] = None,
    universal: Annotated[bool | None, Query()] = None,
    published: Annotated[bool | None, Query(description="Visible des clients")] = None,
    in_stock: Annotated[bool | None, Query()] = None,
    condition: Annotated[Literal["new", "used", "refurbished"] | None, Query()] = None,
):
    items, total = await service.list_items(
        search=search, brand_id=brand_id, vehicle_model_id=vehicle_model_id, year=year,
        category=category, manufacturer=manufacturer, universal=universal,
        published=published, in_stock=in_stock, condition=condition,
        page=pagination.page, limit=pagination.limit,
    )
    return to_page(items, total=total, page=pagination.page, limit=pagination.limit)


@router.get("/facets")
async def catalogue_facets(service: ServiceDep, _user: AdminOnly) -> dict[str, list[str]]:
    """Catégories et fabricants existants (pour les filtres / l'autocomplétion)."""
    return await service.facets()


@router.post("", response_model=CatalogueItemRead, status_code=status.HTTP_201_CREATED)
async def create_catalogue_item(payload: CatalogueItemCreate, service: ServiceDep, _user: AdminOnly):
    return await service.create(payload)


@router.get("/{item_id}", response_model=CatalogueItemRead)
async def get_catalogue_item(item_id: UUID, service: ServiceDep, _user: AdminOnly):
    return await service.get_detail(item_id)


@router.patch("/{item_id}", response_model=CatalogueItemRead)
async def update_catalogue_item(
    item_id: UUID, payload: CatalogueItemUpdate, service: ServiceDep, _user: AdminOnly
):
    return await service.update(item_id, payload)


@router.post("/{item_id}/stock", response_model=CatalogueItemRead)
async def adjust_catalogue_stock(
    item_id: UUID, payload: StockAdjust, service: ServiceDep, _user: AdminOnly
):
    """Réception (+delta), sortie (−delta) ou inventaire (set_to)."""
    return await service.adjust_stock(item_id, set_to=payload.set_to, delta=payload.delta)


@router.delete("/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_catalogue_item(item_id: UUID, service: ServiceDep, _user: AdminOnly):
    await service.delete(item_id)


# --- Photos -----------------------------------------------------------------

@router.post(
    "/{item_id}/photos", response_model=list[PhotoRead], status_code=status.HTTP_201_CREATED
)
async def upload_catalogue_photos(
    item_id: UUID,
    service: ServiceDep,
    _user: AdminOnly,
    files: Annotated[list[UploadFile], File(description="Une ou plusieurs images (JPEG, PNG, WEBP, HEIC…)")],
    caption: Annotated[str | None, Form(max_length=255)] = None,
):
    """Photos choisies dans la galerie (ou prises avec l'appareil photo)."""
    return await service.add_photos(item_id, files, caption)


@router.post(
    "/{item_id}/photos/from-url", response_model=PhotoRead, status_code=status.HTTP_201_CREATED
)
async def import_catalogue_photo_from_url(
    item_id: UUID, payload: PhotoFromUrl, service: ServiceDep, _user: AdminOnly
):
    """Importe une photo depuis un lien en ligne : l'image est téléchargée et copiée dans S3
    (elle reste disponible même si le lien d'origine disparaît)."""
    return await service.add_photo_from_url(item_id, payload.url, payload.caption)


@router.patch("/{item_id}/photos/{photo_id}", response_model=PhotoRead)
async def update_catalogue_photo(
    item_id: UUID, photo_id: UUID, payload: PhotoUpdate, service: ServiceDep, _user: AdminOnly
):
    return await service.update_photo(item_id, photo_id, payload)


@router.delete("/{item_id}/photos/{photo_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_catalogue_photo(
    item_id: UUID, photo_id: UUID, service: ServiceDep, _user: AdminOnly
):
    await service.delete_photo(item_id, photo_id)


# Lecture des images : URL stable, sans authentification, utilisable dans <img src="...">.
# Redirige vers le fichier dans S3 (URL signée à durée limitée, ou URL publique / CDN).
def _redirect(location: str) -> RedirectResponse:
    max_age = 86400 if settings.S3_PUBLIC_BASE_URL else max(settings.S3_PRESIGN_EXPIRES // 2, 0)
    return RedirectResponse(
        location, status_code=status.HTTP_307_TEMPORARY_REDIRECT,
        headers={"Cache-Control": f"private, max-age={max_age}"},
    )


@router.get("/photos/{photo_id}", status_code=307, response_class=RedirectResponse)
async def get_catalogue_photo(photo_id: UUID, service: ServiceDep):
    return _redirect(await service.photo_location(photo_id, thumbnail=False))


@router.get("/photos/{photo_id}/thumbnail", status_code=307, response_class=RedirectResponse)
async def get_catalogue_photo_thumbnail(photo_id: UUID, service: ServiceDep):
    return _redirect(await service.photo_location(photo_id, thumbnail=True))
