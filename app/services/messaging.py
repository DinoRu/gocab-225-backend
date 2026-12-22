"""Messagerie client ↔ vendeur : une seule discussion par client.

Chaque message peut porter la commande concernée (suivi, facture, offre, question du client
depuis la page de la commande) et/ou une fiche produit. La page d'une commande affiche les
messages de cette commande ; la messagerie affiche toute la discussion.

Non-lus : messages de l'autre partie postérieurs à la dernière lecture de la partie courante.
Ouvrir un fil (GET) le marque comme lu pour celui qui le consulte.
"""
import logging
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import UUID

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BusinessRuleError, NotFoundError
from app.models.catalogue import CatalogueItem
from app.models.messaging import Conversation, ConversationMessage, MessageReport, MessageUserFlag
import uuid as _uuid

from fastapi import UploadFile
from starlette.concurrency import run_in_threadpool

from app.core import storage
from app.core.config import settings
from app.services.catalogue_images import process_image
from app.services.conversations import client_conversation
from app.services.shop import _order_totals, _thumb, _ttc, invoice_number
from app.models.sales import SalesClient
from app.models.shop import CatalogueOrder
from app.models.user import User

log = logging.getLogger(__name__)

Side = Literal["client", "admin"]
_EPOCH = datetime(1970, 1, 1)
MAX_PINNED = 3                         # comme WhatsApp : épingler un 4e message retire le plus ancien
DELETE_WINDOW = timedelta(hours=48)    # délai pour supprimer pour tous son propre message
DELETED_TEXT = "Message supprimé"


def _offer_card(order: CatalogueOrder | None) -> dict | None:
    """Résumé de la commande liée à une offre de prix (statut à jour : offerte, acceptée…)."""
    if order is None:
        return None
    total, discount = _order_totals(order)
    return {
        "id": order.id, "order_number": order.order_number, "status": order.status,
        "invoice_number": invoice_number(order), "total_ttc": total, "discount": discount,
        "lines": len(order.items),
    }


def _other(side: Side) -> Side:
    return "admin" if side == "client" else "client"


def _last_read_col(side: Side):
    return Conversation.client_last_read_at if side == "client" else Conversation.admin_last_read_at


def _unread_expr(side: Side):
    """Sous-requête corrélée : nb de messages non lus par `side` dans le fil."""
    return (
        select(func.count(ConversationMessage.id))
        .where(
            ConversationMessage.conversation_id == Conversation.id,
            ConversationMessage.sender_role == _other(side),
            ConversationMessage.created_at > func.coalesce(_last_read_col(side), _EPOCH),
        )
        .correlate(Conversation)
        .scalar_subquery()
    )


def _item_card(item: CatalogueItem | None) -> dict | None:
    if item is None:
        return None
    return {
        "id": item.id, "reference": item.reference, "designation": item.designation,
        "manufacturer": item.manufacturer, "thumbnail_url": _thumb(item),
        "price_ttc": _ttc(item.price), "is_published": item.is_published,
    }


def _sender_name(m: ConversationMessage) -> str | None:
    if m.sender_role == "admin":
        return "Allô Kickas"
    if m.sender is not None:
        return m.sender.full_name or m.sender.username
    return None



def _reply_preview(m: ConversationMessage | None) -> dict | None:
    if m is None:
        return None
    if m.deleted_at is not None:
        return {"id": m.id, "sender_role": m.sender_role, "sender_name": _sender_name(m),
                "body": DELETED_TEXT, "kind": "deleted", "photo_thumbnail_url": None, "item_designation": None}
    body = " ".join((m.body or "").split())
    return {
        "id": m.id, "sender_role": m.sender_role, "sender_name": _sender_name(m),
        "body": body if len(body) <= 160 else body[:157].rstrip() + "…",
        "kind": m.kind, "photo_thumbnail_url": _photo_url(m, thumb=True),
        "item_designation": m.item.designation if m.item is not None else None,
    }


def _photo_url(m: ConversationMessage, *, thumb: bool = False) -> str | None:
    if not m.photo_key:
        return None
    return f"{settings.API_V1_PREFIX}/shop/media/message-photos/{m.id}" + ("/thumbnail" if thumb else "")

class MessagingService:
    def __init__(self, session: AsyncSession, viewer: User | None = None) -> None:
        self.session = session
        # Personne qui consulte : ses marques (important, masqué, signalé) et ses droits de suppression.
        self.viewer = viewer

    @property
    def _viewer_side(self) -> Side | None:
        if self.viewer is None:
            return None
        return "client" if self.viewer.role == "client" else "admin"

    # --- sérialisation --------------------------------------------------------

    async def _last_messages(
        self, ids: list[UUID], *, with_item: bool = False
    ) -> dict[UUID, ConversationMessage]:
        if not ids:
            return {}
        cond = [ConversationMessage.conversation_id.in_(ids)]
        if with_item:
            cond.append(ConversationMessage.item_id.is_not(None))
        sub = (
            select(
                ConversationMessage.id,
                func.row_number().over(
                    partition_by=ConversationMessage.conversation_id,
                    order_by=ConversationMessage.created_at.desc(),
                ).label("rn"),
            )
            .where(*cond)
            .subquery()
        )
        rows = await self.session.scalars(
            select(ConversationMessage).join(sub, sub.c.id == ConversationMessage.id).where(sub.c.rn == 1)
        )
        return {m.conversation_id: m for m in rows}

    @staticmethod
    def _summary(
        c: Conversation, unread: int, last: ConversationMessage | None,
        last_item: CatalogueItem | None = None, avatar_url: str | None = None,
    ) -> dict:
        preview = None
        if last is not None and last.deleted_at is not None:
            preview = "🚫 " + DELETED_TEXT
        elif last is not None:
            preview = last.body if len(last.body) <= 140 else last.body[:139] + "…"
        return {
            "id": c.id,
            "subject": c.subject,
            "client": {"id": c.client.id, "name": c.client.name, "avatar_url": avatar_url,
                       "phone": c.client.phone},
            "order": None,
            "last_message_at": c.last_message_at,
            "last_message_preview": preview,
            "last_sender_role": last.sender_role if last else None,
            "last_item": _item_card(last_item),
            "unread_count": unread,
            "created_at": c.created_at,
        }

    async def _detail(
        self, c: Conversation, *, order: CatalogueOrder | None = None, previous_read: datetime | None = None,
    ) -> dict:
        stmt = select(ConversationMessage).where(ConversationMessage.conversation_id == c.id)
        if order is not None:   # page d'une commande : seulement les messages de cette commande
            stmt = stmt.where(ConversationMessage.order_id == order.id)
        msgs = (
            await self.session.scalars(stmt.order_by(ConversationMessage.created_at, ConversationMessage.id))
        ).all()
        side = self._viewer_side
        flags: dict = {}
        reports: dict = {}
        mine_reported: set = set()
        if msgs and self.viewer is not None:
            ids = [m.id for m in msgs]
            flags = {
                f.message_id: f for f in await self.session.scalars(
                    select(MessageUserFlag).where(
                        MessageUserFlag.user_id == self.viewer.id, MessageUserFlag.message_id.in_(ids)
                    )
                )
            }
            for r in await self.session.scalars(
                select(MessageReport).where(MessageReport.message_id.in_(ids)).order_by(MessageReport.created_at)
            ):
                if r.reporter_id == self.viewer.id:
                    mine_reported.add(r.message_id)
                if side == "admin":
                    reports.setdefault(r.message_id, []).append({
                        "reason": r.reason, "reporter_role": r.reporter_role, "comment": r.comment,
                        "created_at": r.created_at,
                    })
            # « Supprimer pour moi » : le message disparaît du fil de cette personne seulement.
            msgs = [m for m in msgs if not (m.id in flags and flags[m.id].hidden_at is not None)]
        now = datetime.now(timezone.utc)
        last_item = next((m.item for m in reversed(msgs) if m.item is not None and m.deleted_at is None), None)
        avatars = await self._client_avatars([c.client_id])
        data = self._summary(c, 0, msgs[-1] if msgs else None, last_item, avatars.get(c.client_id))

        def one(m: ConversationMessage) -> dict:
            gone = m.deleted_at is not None
            created = m.created_at if m.created_at.tzinfo else m.created_at.replace(tzinfo=timezone.utc)
            return {
                "id": m.id, "body": "" if gone else m.body, "sender_role": m.sender_role,
                "kind": m.kind, "sender_name": _sender_name(m),
                "item": None if gone else _item_card(m.item),
                "sender_avatar_url": m.sender.avatar_url if m.sender and m.sender_role == "client" else None,
                "order": _offer_card(m.order) if m.kind == "offer" and not gone else None,
                "context_order": (
                    {"id": m.order.id, "order_number": m.order.order_number} if m.order is not None else None
                ),
                "photo_url": None if gone else _photo_url(m),
                "photo_thumbnail_url": None if gone else _photo_url(m, thumb=True),
                "reply_to": None if gone else _reply_preview(m.reply_to),
                "pinned": m.pinned_at is not None and not gone,
                "starred": m.id in flags and flags[m.id].starred_at is not None,
                "deleted": gone,
                "forwarded": m.forwarded,
                "can_delete": (
                    not gone and side == m.sender_role and m.kind in ("text", "photo")
                    and now - created <= DELETE_WINDOW
                ),
                "reported": m.id in mine_reported,
                "reports": reports.get(m.id, []),
                "created_at": m.created_at,
            }

        data["messages"] = [one(m) for m in msgs]
        pinned = sorted(
            (m for m in msgs if m.pinned_at is not None and m.deleted_at is None),
            key=lambda m: m.pinned_at, reverse=True,
        )
        data["pinned_messages"] = [_reply_preview(m) for m in pinned]
        data["focus_order"] = {"id": order.id, "order_number": order.order_number} if order else None
        if side is not None:
            data["peer_last_read_at"] = c.admin_last_read_at if side == "client" else c.client_last_read_at
            data["my_previous_read_at"] = (
                previous_read if previous_read is not None
                else (c.client_last_read_at if side == "client" else c.admin_last_read_at)
            )
        return data

    # --- lecture --------------------------------------------------------------

    async def list(
        self, side: Side, *, client_id: UUID | None = None, unread_only: bool = False,
        search: str | None = None, page: int = 1, limit: int = 20,
    ) -> tuple[list[dict], int]:
        unread = _unread_expr(side).label("unread")
        # Un fil de commande ouvert sans message n'apparaît pas dans les listes.
        has_messages = (
            select(ConversationMessage.id)
            .where(ConversationMessage.conversation_id == Conversation.id)
            .correlate(Conversation)
            .exists()
        )
        stmt = select(Conversation, unread).where(has_messages)
        if client_id is not None:
            stmt = stmt.where(Conversation.client_id == client_id)
        if unread_only:
            stmt = stmt.where(_unread_expr(side) > 0)
        if search:
            like = f"%{search.strip()}%"
            about_order = (
                select(ConversationMessage.id)
                .join(CatalogueOrder, CatalogueOrder.id == ConversationMessage.order_id)
                .where(ConversationMessage.conversation_id == Conversation.id,
                       CatalogueOrder.order_number.ilike(like))
                .correlate(Conversation).exists()
            )
            stmt = (
                stmt.join(SalesClient, SalesClient.id == Conversation.client_id)
                .where(or_(SalesClient.name.ilike(like), about_order))
            )
        stmt = stmt.order_by(Conversation.last_message_at.desc())

        count_stmt = select(func.count()).select_from(stmt.with_only_columns(Conversation.id).subquery())
        total = await self.session.scalar(count_stmt) or 0
        rows = (await self.session.execute(stmt.offset((page - 1) * limit).limit(limit))).all()
        ids = [c.id for c, _ in rows]
        lasts = await self._last_messages(ids)
        items = await self._last_messages(ids, with_item=True)
        avatars = await self._client_avatars({c.client_id for c, _ in rows})
        return [
            self._summary(c, n, lasts.get(c.id), items[c.id].item if c.id in items else None,
                          avatars.get(c.client_id))
            for c, n in rows
        ], total

    async def _client_avatars(self, client_ids) -> dict:
        """Photo de profil de chaque client (compte boutique le plus récemment mis à jour)."""
        ids = [i for i in client_ids if i]
        if not ids:
            return {}
        users = await self.session.scalars(
            select(User).where(User.client_id.in_(ids), User.avatar_id.is_not(None))
            .order_by(User.updated_at)
        )
        return {u.client_id: u.avatar_url for u in users}   # le dernier l'emporte

    async def unread_total(self, side: Side, *, client_id: UUID | None = None) -> int:
        stmt = (
            select(func.count(ConversationMessage.id))
            .join(Conversation, Conversation.id == ConversationMessage.conversation_id)
            .where(
                ConversationMessage.sender_role == _other(side),
                ConversationMessage.created_at > func.coalesce(_last_read_col(side), _EPOCH),
            )
        )
        if client_id is not None:
            stmt = stmt.where(Conversation.client_id == client_id)
        return await self.session.scalar(stmt) or 0

    async def _get(self, conversation_id: UUID, *, client_id: UUID | None = None) -> Conversation:
        c = await self.session.get(Conversation, conversation_id)
        if c is None or (client_id is not None and c.client_id != client_id):
            raise NotFoundError("Conversation introuvable.")
        return c

    async def get(self, side: Side, conversation_id: UUID, *, client_id: UUID | None = None,
                  order: CatalogueOrder | None = None) -> dict:
        c = await self._get(conversation_id, client_id=client_id)
        col = "client_last_read_at" if side == "client" else "admin_last_read_at"
        previous = getattr(c, col) or _EPOCH
        setattr(c, col, func.now())
        await self.session.commit()
        await self.session.refresh(c)
        return await self._detail(c, order=order, previous_read=previous)

    async def mine(self, client_id: UUID) -> dict:
        """Discussion du client (créée au besoin), marquée comme lue."""
        c = await client_conversation(self.session, client_id)
        await self.session.commit()
        return await self.get("client", c.id, client_id=client_id)

    # --- écriture -------------------------------------------------------------

    async def _order_of(self, c: Conversation, order_id: UUID | None) -> CatalogueOrder | None:
        if order_id is None:
            return None
        order = await self.session.get(CatalogueOrder, order_id)
        if order is None or order.client_id != c.client_id:
            raise NotFoundError("Commande introuvable.")
        return order

    async def _reply_target(self, c: Conversation, reply_to_id: UUID | None) -> UUID | None:
        """Le message cité doit appartenir au même fil."""
        if reply_to_id is None:
            return None
        target = await self.session.scalar(
            select(ConversationMessage.id).where(
                ConversationMessage.id == reply_to_id, ConversationMessage.conversation_id == c.id
            )
        )
        if target is None:
            raise NotFoundError("Le message auquel vous répondez est introuvable.")
        return target

    async def _add_message(
        self, c: Conversation, user: User, side: Side, body: str, item_id: UUID | None = None,
        order_id: UUID | None = None, reply_to_id: UUID | None = None,
    ) -> None:
        body = body.strip()
        if not body:
            raise BusinessRuleError("Le message est vide.")
        if item_id is not None:
            item = await self.session.get(CatalogueItem, item_id)
            # Un client ne peut joindre qu'une fiche visible dans la boutique.
            if item is None or (side == "client" and not item.is_published):
                raise NotFoundError("Pièce introuvable.")
        self.session.add(ConversationMessage(
            conversation_id=c.id, sender_id=user.id, sender_role=side, body=body, item_id=item_id,
            order_id=order_id, reply_to_id=await self._reply_target(c, reply_to_id),
        ))
        c.last_message_at = func.now()
        setattr(c, "client_last_read_at" if side == "client" else "admin_last_read_at", func.now())

    async def post_photo(
        self, side: Side, user: User, conversation_id: UUID, file: UploadFile, body: str | None, *,
        client_id: UUID | None = None, order_id: UUID | None = None, reply_to_id: UUID | None = None,
    ) -> dict:
        """Photo jointe (carte grise, pièce à identifier, pièce reçue abîmée…)."""
        c = await self._get(conversation_id, client_id=client_id)
        order = await self._order_of(c, order_id)
        reply_to = await self._reply_target(c, reply_to_id)
        img = await run_in_threadpool(process_image, await file.read())
        pid = _uuid.uuid4()
        key = f"messages/{c.id}/{pid}.jpg"
        thumb = f"messages/{c.id}/{pid}_thumb.jpg"
        await storage.put_object(key, img.data, img.content_type)
        await storage.put_object(thumb, img.thumbnail, img.content_type)
        try:
            self.session.add(ConversationMessage(
                id=pid, conversation_id=c.id, sender_id=user.id, sender_role=side,
                body=(body or "").strip() or "📷 Photo", order_id=order_id, kind="photo",
                photo_key=key, photo_thumb_key=thumb, reply_to_id=reply_to,
            ))
            c.last_message_at = func.now()
            setattr(c, "client_last_read_at" if side == "client" else "admin_last_read_at", func.now())
            await self.session.commit()
        except BaseException:
            await self.session.rollback()
            await storage.delete_objects([key, thumb])
            raise
        await self.session.refresh(c)
        return await self._detail(c, order=order)

    async def photo_location(self, message_id: UUID, *, thumbnail: bool) -> str:
        col = ConversationMessage.photo_thumb_key if thumbnail else ConversationMessage.photo_key
        key = await self.session.scalar(select(col).where(ConversationMessage.id == message_id))
        if key is None:
            raise NotFoundError("Photo introuvable.")
        return storage.public_url(key)

    async def post(
        self, side: Side, user: User, conversation_id: UUID, body: str, *,
        client_id: UUID | None = None, item_id: UUID | None = None, order_id: UUID | None = None,
        reply_to_id: UUID | None = None,
    ) -> dict:
        """Envoie un message. Avec `order_id` (page de la commande), il est rattaché à la commande
        et seule la discussion de cette commande est renvoyée."""
        c = await self._get(conversation_id, client_id=client_id)
        order = await self._order_of(c, order_id)
        await self._add_message(c, user, side, body, item_id, order_id, reply_to_id)
        await self.session.commit()
        await self.session.refresh(c)
        return await self._detail(c, order=order)

    async def create_general(
        self, side: Side, user: User, client_id: UUID, subject: str, body: str,
        item_id: UUID | None = None,
    ) -> dict:
        """Nouveau message dans la discussion du client (le sujet n'est plus utilisé)."""
        if await self.session.get(SalesClient, client_id) is None:
            raise NotFoundError("Client introuvable.")
        c = await client_conversation(self.session, client_id)
        await self._add_message(c, user, side, body, item_id)
        await self.session.commit()
        await self.session.refresh(c)
        return await self._detail(c)

    async def for_order(self, side: Side, order_id: UUID, *, client_id: UUID | None = None) -> dict:
        """Messages de la commande dans la discussion du client (créée au besoin). Marquée comme lue."""
        order = await self.session.get(CatalogueOrder, order_id)
        if order is None or (client_id is not None and order.client_id != client_id):
            raise NotFoundError("Commande introuvable.")
        c = await client_conversation(self.session, order.client_id)
        await self.session.commit()
        return await self.get(side, c.id, client_id=client_id, order=order)

    # --- actions sur un message -------------------------------------------------

    async def _message(self, c: Conversation, message_id: UUID) -> ConversationMessage:
        m = await self.session.get(ConversationMessage, message_id)
        if m is None or m.conversation_id != c.id:
            raise NotFoundError("Message introuvable.")
        return m

    async def _flag(self, message_id: UUID, user: User) -> MessageUserFlag:
        f = await self.session.get(MessageUserFlag, (message_id, user.id))
        if f is None:
            f = MessageUserFlag(message_id=message_id, user_id=user.id)
            self.session.add(f)
        return f

    async def _after(self, c: Conversation, order_id: UUID | None) -> dict:
        await self.session.commit()
        await self.session.refresh(c)
        return await self._detail(c, order=await self._order_of(c, order_id))

    async def pin(
        self, user: User, conversation_id: UUID, message_id: UUID, on: bool, *,
        client_id: UUID | None = None, order_id: UUID | None = None,
    ) -> dict:
        """Épingler / désépingler (visible des deux côtés). Au-delà de 3, le plus ancien est retiré."""
        c = await self._get(conversation_id, client_id=client_id)
        m = await self._message(c, message_id)
        if on:
            if m.deleted_at is not None:
                raise BusinessRuleError("Un message supprimé ne peut pas être épinglé.")
            if m.pinned_at is None:
                others = (await self.session.scalars(
                    select(ConversationMessage).where(
                        ConversationMessage.conversation_id == c.id, ConversationMessage.pinned_at.is_not(None),
                        ConversationMessage.deleted_at.is_(None),
                    ).order_by(ConversationMessage.pinned_at)
                )).all()
                for old in others[: max(0, len(others) - MAX_PINNED + 1)]:
                    old.pinned_at = None
                    old.pinned_by_id = None
                m.pinned_at = func.now()
                m.pinned_by_id = user.id
        else:
            m.pinned_at = None
            m.pinned_by_id = None
        return await self._after(c, order_id)

    async def star(
        self, user: User, conversation_id: UUID, message_id: UUID, on: bool, *,
        client_id: UUID | None = None, order_id: UUID | None = None,
    ) -> dict:
        """Marquer comme important (personnel : l'autre partie ne le voit pas)."""
        c = await self._get(conversation_id, client_id=client_id)
        m = await self._message(c, message_id)
        f = await self._flag(m.id, user)
        f.starred_at = func.now() if on else None
        return await self._after(c, order_id)

    async def report(
        self, side: Side, user: User, conversation_id: UUID, message_id: UUID, reason: str,
        comment: str | None, *, client_id: UUID | None = None, order_id: UUID | None = None,
    ) -> dict:
        """Signaler un message de l'autre partie (un seul signalement par personne, mis à jour)."""
        c = await self._get(conversation_id, client_id=client_id)
        m = await self._message(c, message_id)
        if m.sender_role == side:
            raise BusinessRuleError("Vous ne pouvez pas signaler vos propres messages.")
        r = await self.session.scalar(
            select(MessageReport).where(MessageReport.message_id == m.id, MessageReport.reporter_id == user.id)
        )
        if r is None:
            r = MessageReport(message_id=m.id, reporter_id=user.id, reporter_role=side, reason=reason)
            self.session.add(r)
        r.reason = reason
        r.comment = (comment or "").strip() or None
        r.resolved_at = None
        log.warning("Message %s signalé par %s (%s) : %s", m.id, side, user.id, reason)
        return await self._after(c, order_id)

    async def delete(
        self, side: Side, user: User, conversation_id: UUID, message_id: UUID, scope: str, *,
        client_id: UUID | None = None, order_id: UUID | None = None,
    ) -> dict:
        """`everyone` : son propre message (texte ou photo), dans les 48 h ; `me` : le masquer pour soi."""
        c = await self._get(conversation_id, client_id=client_id)
        m = await self._message(c, message_id)
        if scope == "me":
            f = await self._flag(m.id, user)
            f.hidden_at = func.now()
            return await self._after(c, order_id)
        if m.sender_role != side:
            raise BusinessRuleError("Vous ne pouvez supprimer pour tous que vos propres messages.")
        if m.kind not in ("text", "photo"):
            raise BusinessRuleError("Les offres et factures ne peuvent pas être supprimées.")
        created = m.created_at if m.created_at.tzinfo else m.created_at.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) - created > DELETE_WINDOW:
            raise BusinessRuleError("Ce message a plus de 48 h : il ne peut plus être supprimé pour tous.")
        if m.deleted_at is None:
            m.deleted_at = func.now()
            m.deleted_by_id = user.id
            m.pinned_at = None
            m.pinned_by_id = None
        return await self._after(c, order_id)

    async def forward(self, user: User, conversation_id: UUID, message_id: UUID, targets: "list[UUID]") -> int:
        """Équipe : transférer un message (texte, photo, fiche produit) vers d'autres discussions client."""
        c = await self._get(conversation_id)
        m = await self._message(c, message_id)
        if m.deleted_at is not None:
            raise BusinessRuleError("Ce message a été supprimé.")
        if m.kind not in ("text", "photo"):
            raise BusinessRuleError("Les offres et factures ne se transfèrent pas : créez-en une pour ce client.")
        convs = (await self.session.scalars(
            select(Conversation).where(Conversation.id.in_(set(targets)))
        )).all()
        if len(convs) != len(set(targets)):
            raise NotFoundError("Discussion introuvable.")
        for target in convs:
            self.session.add(ConversationMessage(
                conversation_id=target.id, sender_id=user.id, sender_role="admin", body=m.body,
                item_id=m.item_id, kind=m.kind, photo_key=m.photo_key, photo_thumb_key=m.photo_thumb_key,
                forwarded=True,
            ))
            target.last_message_at = func.now()
            target.admin_last_read_at = func.now()
        await self.session.commit()
        return len(convs)

