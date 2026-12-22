"""Retours et garantie de compatibilité (client + vendeur)."""
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from app.api.auth_deps import AdminOnly, ClientUser
from app.api.deps import SessionDep
from app.services.returns import ReturnService

router = APIRouter(prefix="/shop", tags=["boutique — retours"])
admin_router = APIRouter(tags=["boutique — retours (admin)"])


class ReturnLineIn(BaseModel):
    order_item_id: UUID
    quantity: int = Field(ge=0, le=1000)


class ReturnCreate(BaseModel):
    reason: Literal["incompatible", "defective", "wrong_item", "damaged", "other"]
    lines: list[ReturnLineIn] = Field(min_length=1, max_length=50)
    vehicle: str | None = Field(default=None, max_length=160)
    description: str | None = Field(default=None, max_length=2000)


class ReturnAction(BaseModel):
    action: Literal["approve", "reject", "receive", "resolve"]
    note: str | None = Field(default=None, max_length=500)
    guarantee: bool | None = None          # approve : appliquer / retirer la garantie
    restock: bool = False                  # receive : remettre en stock
    resolution: Literal["refund", "exchange"] | None = None
    refund_amount: float | None = Field(default=None, gt=0)


@router.get("/orders/{order_id}/returns")
async def order_returns(order_id: UUID, session: SessionDep, user: ClientUser):
    """Pièces encore retournables (délai, garantie) et retours déjà demandés."""
    return await ReturnService(session).for_order(user, order_id)


@router.post("/orders/{order_id}/returns", status_code=201)
async def create_return(order_id: UUID, payload: ReturnCreate, session: SessionDep, user: ClientUser):
    return await ReturnService(session).create(user, order_id, payload.model_dump())


@admin_router.get("/marketplace/returns")
async def list_returns(
    session: SessionDep, _user: AdminOnly,
    status: Annotated[Literal["requested", "approved", "rejected", "received", "resolved"] | None, Query()] = None,
    open_only: Annotated[bool, Query()] = False,
    page: Annotated[int, Query(ge=1)] = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    return await ReturnService(session).admin_list(status=status, open_only=open_only, page=page, limit=limit)


@admin_router.get("/catalogue-orders/{order_id}/returns")
async def admin_order_returns(order_id: UUID, session: SessionDep, _user: AdminOnly):
    return await ReturnService(session).admin_for_order(order_id)


@admin_router.post("/marketplace/returns/{return_id}/action")
async def return_action(return_id: UUID, payload: ReturnAction, session: SessionDep, user: AdminOnly):
    return await ReturnService(session).act(user, return_id, payload.model_dump())
