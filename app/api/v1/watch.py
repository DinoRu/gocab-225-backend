"""Pièces suivies : favoris et « Prévenez-moi » (client), demande des clients (admin)."""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel

from app.api.auth_deps import AdminOnly, ClientUser
from app.api.deps import SessionDep
from app.core.pagination import PaginationDep
from app.models.watch import Favorite, StockAlert
from app.schemas.common import Page, to_page
from app.schemas.shop import ProductSummary
from app.services.watch import WatchService

router = APIRouter(prefix="/shop", tags=["boutique — pièces suivies"])
admin_router = APIRouter(prefix="/catalogue-demand", tags=["boutique — admin"])


def get_service(session: SessionDep) -> WatchService:
    return WatchService(session)


ServiceDep = Annotated[WatchService, Depends(get_service)]


class Watched(BaseModel):
    favorites: list[UUID]
    stock_alerts: list[UUID]


class DemandRow(BaseModel):
    item_id: UUID
    reference: str
    designation: str
    stock_quantity: int
    waiting: int
    favorites: int


@router.get("/watched", response_model=Watched)
async def watched(service: ServiceDep, user: ClientUser):
    return await service.watched(user)


@router.get("/favorites", response_model=Page[ProductSummary])
async def list_favorites(service: ServiceDep, pagination: PaginationDep, user: ClientUser):
    items, total = await service.list_favorites(user, page=pagination.page, limit=pagination.limit)
    return to_page(items, total=total, page=pagination.page, limit=pagination.limit)


@router.put("/favorites/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
async def add_favorite(item_id: UUID, service: ServiceDep, user: ClientUser):
    await service.add_favorite(user, item_id)


@router.delete("/favorites/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_favorite(item_id: UUID, service: ServiceDep, user: ClientUser):
    await service.remove(Favorite, user, item_id)


@router.put("/stock-alerts/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
async def add_stock_alert(item_id: UUID, service: ServiceDep, user: ClientUser):
    """« Prévenez-moi » : une notification au retour en stock, puis l'alerte s'efface."""
    await service.add_stock_alert(user, item_id)


@router.delete("/stock-alerts/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_stock_alert(item_id: UUID, service: ServiceDep, user: ClientUser):
    await service.remove(StockAlert, user, item_id)


@admin_router.get("", response_model=list[DemandRow])
async def demand(service: ServiceDep, _admin: AdminOnly):
    return await service.demand()
