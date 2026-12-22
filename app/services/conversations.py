"""Discussion unique d'un client avec le vendeur (créée à la première utilisation)."""
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.messaging import Conversation, ConversationMessage

DEFAULT_SUBJECT = "Allô Kickas"


async def client_conversation(session: AsyncSession, client_id: UUID) -> Conversation:
    conv = await session.scalar(select(Conversation).where(Conversation.client_id == client_id))
    if conv is None:
        await session.execute(
            insert(Conversation).values(client_id=client_id, subject=DEFAULT_SUBJECT)
            .on_conflict_do_nothing(constraint="uq_conversations_client")
        )
        conv = await session.scalar(select(Conversation).where(Conversation.client_id == client_id))
    return conv


async def post_message(
    session: AsyncSession, client_id: UUID, body: str, *, role: str, sender_id: UUID | None = None,
    order_id: UUID | None = None, item_id: UUID | None = None, kind: str = "text",
) -> Conversation:
    """Ajoute un message à la discussion du client (et la marque lue pour l'expéditeur)."""
    conv = await client_conversation(session, client_id)
    session.add(ConversationMessage(
        conversation_id=conv.id, sender_id=sender_id, sender_role=role, body=body,
        order_id=order_id, item_id=item_id, kind=kind,
    ))
    conv.last_message_at = func.now()
    if role == "client":
        conv.client_last_read_at = func.now()
    else:
        conv.admin_last_read_at = func.now()
    return conv
