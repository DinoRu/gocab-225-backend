"""Messagerie : /shop/conversations (client) et /conversations (admin)."""
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status

from app.api.auth_deps import AdminOnly, ClientUser, CurrentUserDep
from app.api.deps import SessionDep
from app.core.exceptions import BusinessRuleError
from app.core.pagination import PaginationDep
from app.schemas.common import Page, to_page
from app.schemas.messaging import (
    ConversationCreate, ConversationDetail, ConversationSummary, ForwardResult, MessageCreate,
    MessageForward, MessageReportCreate, UnreadCount,
)
from app.services.messaging import MessagingService

router = APIRouter(prefix="/shop/conversations", tags=["messagerie — client"])
order_router = APIRouter(prefix="/shop/orders", tags=["messagerie — client"])
admin_router = APIRouter(prefix="/conversations", tags=["messagerie — admin"])


def get_service(session: SessionDep, viewer: CurrentUserDep) -> MessagingService:
    return MessagingService(session, viewer)


ServiceDep = Annotated[MessagingService, Depends(get_service)]


def _client_id(user):
    if user.client_id is None:
        raise BusinessRuleError("Ce compte n'est rattaché à aucune fiche client.")
    return user.client_id


# --- Client -------------------------------------------------------------------

@router.get("", response_model=Page[ConversationSummary])
async def my_conversations(service: ServiceDep, pagination: PaginationDep, user: ClientUser):
    items, total = await service.list(
        "client", client_id=_client_id(user), page=pagination.page, limit=pagination.limit,
    )
    return to_page(items, total=total, page=pagination.page, limit=pagination.limit)


@router.get("/unread-count", response_model=UnreadCount)
async def my_unread(service: ServiceDep, user: ClientUser):
    return {"unread": await service.unread_total("client", client_id=_client_id(user))}


@router.get("/mine", response_model=ConversationDetail)
async def my_discussion(service: ServiceDep, user: ClientUser):
    """La discussion du client avec le vendeur (une seule, créée au besoin)."""
    return await service.mine(_client_id(user))


@router.post("", response_model=ConversationDetail, status_code=status.HTTP_201_CREATED)
async def start_conversation(payload: ConversationCreate, service: ServiceDep, user: ClientUser):
    """Message dans la discussion du client (question avant achat, compatibilité…)."""
    return await service.create_general(
        "client", user, _client_id(user), payload.subject or "", payload.body, payload.item_id
    )


@router.get("/{conversation_id}", response_model=ConversationDetail)
async def my_conversation(conversation_id: UUID, service: ServiceDep, user: ClientUser):
    return await service.get("client", conversation_id, client_id=_client_id(user))


@router.post("/{conversation_id}/messages", response_model=ConversationDetail)
async def my_reply(
    conversation_id: UUID, payload: MessageCreate, service: ServiceDep, user: ClientUser
):
    return await service.post(
        "client", user, conversation_id, payload.body,
        client_id=_client_id(user), item_id=payload.item_id, order_id=payload.order_id,
        reply_to_id=payload.reply_to_id,
    )


@router.post("/{conversation_id}/photo", response_model=ConversationDetail)
async def my_photo(
    conversation_id: UUID, service: ServiceDep, user: ClientUser,
    file: Annotated[UploadFile, File(description="Photo (carte grise, pièce…)")],
    body: Annotated[str | None, Form(max_length=2000)] = None,
    order_id: Annotated[UUID | None, Form()] = None,
    reply_to_id: Annotated[UUID | None, Form()] = None,
):
    return await service.post_photo("client", user, conversation_id, file, body,
                                    client_id=_client_id(user), order_id=order_id, reply_to_id=reply_to_id)


# --- Actions sur un message (client) -------------------------------------------
# `order_id` (facultatif) : page d'une commande, la réponse ne contient que les messages de la commande.

OrderFocus = Annotated[UUID | None, Query(description="Renvoyer seulement les messages de cette commande")]
DeleteScope = Annotated[Literal["everyone", "me"], Query(description="everyone : pour tous ; me : pour moi")]


@router.put("/{conversation_id}/messages/{message_id}/pin", response_model=ConversationDetail)
async def my_pin(conversation_id: UUID, message_id: UUID, service: ServiceDep, user: ClientUser,
                 order_id: OrderFocus = None):
    return await service.pin(user, conversation_id, message_id, True, client_id=_client_id(user), order_id=order_id)


@router.delete("/{conversation_id}/messages/{message_id}/pin", response_model=ConversationDetail)
async def my_unpin(conversation_id: UUID, message_id: UUID, service: ServiceDep, user: ClientUser,
                   order_id: OrderFocus = None):
    return await service.pin(user, conversation_id, message_id, False, client_id=_client_id(user), order_id=order_id)


@router.put("/{conversation_id}/messages/{message_id}/star", response_model=ConversationDetail)
async def my_star(conversation_id: UUID, message_id: UUID, service: ServiceDep, user: ClientUser,
                  order_id: OrderFocus = None):
    return await service.star(user, conversation_id, message_id, True, client_id=_client_id(user), order_id=order_id)


@router.delete("/{conversation_id}/messages/{message_id}/star", response_model=ConversationDetail)
async def my_unstar(conversation_id: UUID, message_id: UUID, service: ServiceDep, user: ClientUser,
                    order_id: OrderFocus = None):
    return await service.star(user, conversation_id, message_id, False, client_id=_client_id(user), order_id=order_id)


@router.post("/{conversation_id}/messages/{message_id}/report", response_model=ConversationDetail)
async def my_report(conversation_id: UUID, message_id: UUID, payload: MessageReportCreate, service: ServiceDep,
                    user: ClientUser, order_id: OrderFocus = None):
    return await service.report("client", user, conversation_id, message_id, payload.reason, payload.comment,
                                client_id=_client_id(user), order_id=order_id)


@router.delete("/{conversation_id}/messages/{message_id}", response_model=ConversationDetail)
async def my_delete(conversation_id: UUID, message_id: UUID, service: ServiceDep, user: ClientUser,
                    scope: DeleteScope = "me", order_id: OrderFocus = None):
    return await service.delete("client", user, conversation_id, message_id, scope,
                                client_id=_client_id(user), order_id=order_id)


@order_router.post("/{order_id}/conversation", response_model=ConversationDetail)
async def my_order_conversation(order_id: UUID, service: ServiceDep, user: ClientUser):
    """Fil de discussion de la commande (créé au premier accès)."""
    return await service.for_order("client", order_id, client_id=_client_id(user))


# --- Admin --------------------------------------------------------------------

class AdminConversationCreate(ConversationCreate):
    client_id: UUID


@admin_router.get("", response_model=Page[ConversationSummary])
async def admin_conversations(
    service: ServiceDep, pagination: PaginationDep, _user: AdminOnly,
    unread: Annotated[bool, Query(description="Uniquement les fils avec des non-lus")] = False,
    client_id: Annotated[UUID | None, Query()] = None,
    search: Annotated[str | None, Query(max_length=120)] = None,
):
    items, total = await service.list(
        "admin", client_id=client_id, unread_only=unread, search=search,
        page=pagination.page, limit=pagination.limit,
    )
    return to_page(items, total=total, page=pagination.page, limit=pagination.limit)


@admin_router.get("/unread-count", response_model=UnreadCount)
async def admin_unread(service: ServiceDep, _user: AdminOnly):
    return {"unread": await service.unread_total("admin")}


@admin_router.post("", response_model=ConversationDetail, status_code=status.HTTP_201_CREATED)
async def admin_start_conversation(
    payload: AdminConversationCreate, service: ServiceDep, user: AdminOnly
):
    return await service.create_general(
        "admin", user, payload.client_id, payload.subject, payload.body, payload.item_id
    )


@admin_router.post("/for-order/{order_id}", response_model=ConversationDetail)
async def admin_order_conversation(order_id: UUID, service: ServiceDep, _user: AdminOnly):
    return await service.for_order("admin", order_id)


@admin_router.get("/{conversation_id}", response_model=ConversationDetail)
async def admin_conversation(conversation_id: UUID, service: ServiceDep, _user: AdminOnly):
    return await service.get("admin", conversation_id)


@admin_router.post("/{conversation_id}/messages", response_model=ConversationDetail)
async def admin_reply(
    conversation_id: UUID, payload: MessageCreate, service: ServiceDep, user: AdminOnly
):
    return await service.post(
        "admin", user, conversation_id, payload.body, item_id=payload.item_id, order_id=payload.order_id,
        reply_to_id=payload.reply_to_id,
    )


@admin_router.post("/{conversation_id}/photo", response_model=ConversationDetail)
async def admin_photo(
    conversation_id: UUID, service: ServiceDep, user: AdminOnly,
    file: Annotated[UploadFile, File()],
    body: Annotated[str | None, Form(max_length=2000)] = None,
    order_id: Annotated[UUID | None, Form()] = None,
    reply_to_id: Annotated[UUID | None, Form()] = None,
):
    return await service.post_photo("admin", user, conversation_id, file, body, order_id=order_id,
                                    reply_to_id=reply_to_id)


# --- Actions sur un message (équipe) -------------------------------------------

@admin_router.put("/{conversation_id}/messages/{message_id}/pin", response_model=ConversationDetail)
async def admin_pin(conversation_id: UUID, message_id: UUID, service: ServiceDep, user: AdminOnly,
                    order_id: OrderFocus = None):
    return await service.pin(user, conversation_id, message_id, True, order_id=order_id)


@admin_router.delete("/{conversation_id}/messages/{message_id}/pin", response_model=ConversationDetail)
async def admin_unpin(conversation_id: UUID, message_id: UUID, service: ServiceDep, user: AdminOnly,
                      order_id: OrderFocus = None):
    return await service.pin(user, conversation_id, message_id, False, order_id=order_id)


@admin_router.put("/{conversation_id}/messages/{message_id}/star", response_model=ConversationDetail)
async def admin_star(conversation_id: UUID, message_id: UUID, service: ServiceDep, user: AdminOnly,
                     order_id: OrderFocus = None):
    return await service.star(user, conversation_id, message_id, True, order_id=order_id)


@admin_router.delete("/{conversation_id}/messages/{message_id}/star", response_model=ConversationDetail)
async def admin_unstar(conversation_id: UUID, message_id: UUID, service: ServiceDep, user: AdminOnly,
                       order_id: OrderFocus = None):
    return await service.star(user, conversation_id, message_id, False, order_id=order_id)


@admin_router.post("/{conversation_id}/messages/{message_id}/report", response_model=ConversationDetail)
async def admin_report(conversation_id: UUID, message_id: UUID, payload: MessageReportCreate,
                       service: ServiceDep, user: AdminOnly, order_id: OrderFocus = None):
    return await service.report("admin", user, conversation_id, message_id, payload.reason, payload.comment,
                                order_id=order_id)


@admin_router.delete("/{conversation_id}/messages/{message_id}", response_model=ConversationDetail)
async def admin_delete(conversation_id: UUID, message_id: UUID, service: ServiceDep, user: AdminOnly,
                       scope: DeleteScope = "me", order_id: OrderFocus = None):
    return await service.delete("admin", user, conversation_id, message_id, scope, order_id=order_id)


@admin_router.post("/{conversation_id}/messages/{message_id}/forward", response_model=ForwardResult)
async def admin_forward(conversation_id: UUID, message_id: UUID, payload: MessageForward,
                        service: ServiceDep, user: AdminOnly):
    """Transférer vers d'autres discussions client (5 au plus)."""
    return {"forwarded": await service.forward(user, conversation_id, message_id, payload.conversation_ids)}

