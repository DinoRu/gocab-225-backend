"""Application mobile : boîte de notifications du client (cloche)."""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from app.api.auth_deps import ClientUser
from app.api.deps import SessionDep
from app.core.pagination import PaginationDep
from app.schemas.common import Page, to_page
from app.schemas.notification import NotificationRead, UnreadCount
from app.services.notifications import NotificationService

router = APIRouter(prefix="/shop/notifications", tags=["boutique — notifications"])


@router.get("", response_model=Page[NotificationRead])
async def list_notifications(
    session: SessionDep, user: ClientUser, pagination: PaginationDep,
    unread: Annotated[bool, Query(description="Seulement les non lues")] = False,
):
    items, total = await NotificationService(session).list(
        user.id, unread_only=unread, page=pagination.page, limit=pagination.limit,
    )
    return to_page(items, total=total, page=pagination.page, limit=pagination.limit)


@router.get("/unread-count", response_model=UnreadCount)
async def unread_count(session: SessionDep, user: ClientUser):
    return {"unread": await NotificationService(session).unread_count(user.id)}


@router.post("/read-all", response_model=UnreadCount)
async def read_all(session: SessionDep, user: ClientUser):
    await NotificationService(session).mark_all_read(user.id)
    return {"unread": 0}


@router.post("/{notification_id}/read", response_model=NotificationRead)
async def read_one(notification_id: UUID, session: SessionDep, user: ClientUser):
    return await NotificationService(session).mark_read(user.id, notification_id)
