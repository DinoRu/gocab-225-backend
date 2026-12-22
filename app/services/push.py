"""Notifications push de l'application mobile (Firebase Cloud Messaging, API HTTP v1).

Déclenchement automatique, sans appel dans chaque service :
- tout nouveau message de l'équipe (sender_role = "admin") dans la discussion d'un client :
  suivi de commande, code de retrait, offre de prix, facture, réponse du vendeur, retours… ;
- tout changement de statut de commande qui n'est pas déjà accompagné d'un message
  (confirmée, annulée, livrée…) et la réception du paiement.

Les événements sont relevés au flush de la session SQLAlchemy et envoyés APRÈS le commit
(jamais pour une transaction annulée), dans une tâche asyncio avec sa propre session :
l'envoi ne ralentit ni ne fait échouer la requête qui l'a provoqué.

Sans identifiants FCM, mode « journal » : les notifications sont écrites dans les logs
(et gardées dans OUTBOX en DEBUG) au lieu d'être envoyées.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import jwt
from sqlalchemy import delete, event, func, inspect, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.device import DeviceToken
from app.models.messaging import Conversation, ConversationMessage
from app.models.notification import Notification
from app.models.shop import CatalogueOrder
from app.models.user import User

log = logging.getLogger(__name__)

FCM_SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
_EVENTS_KEY = "push_events"
_SILENCED_KEY = "push_silenced_orders"

# Notifications simulées (mode journal, DEBUG) : consultables via GET /devices/outbox.
OUTBOX: deque[dict[str, Any]] = deque(maxlen=200)
_TASKS: set[asyncio.Task] = set()


# --- Identifiants FCM -----------------------------------------------------------------

_credentials: dict | None = None
_credentials_loaded = False
_access_token: tuple[str, float] | None = None  # (jeton, expiration epoch)
_token_lock = asyncio.Lock()


def _load_credentials() -> dict | None:
    global _credentials, _credentials_loaded
    if _credentials_loaded:
        return _credentials
    _credentials_loaded = True
    raw = settings.FCM_CREDENTIALS_JSON
    if not raw and settings.FCM_CREDENTIALS_FILE:
        path = Path(settings.FCM_CREDENTIALS_FILE)
        if path.is_file():
            raw = path.read_text()
        else:
            log.error("FCM_CREDENTIALS_FILE introuvable : %s — notifications en mode journal.", path)
    if raw:
        try:
            creds = json.loads(raw)
            if creds.get("type") == "service_account" and creds.get("private_key") and creds.get("client_email"):
                _credentials = creds
            else:
                log.error("Identifiants FCM invalides (compte de service attendu) — mode journal.")
        except json.JSONDecodeError:
            log.error("Identifiants FCM illisibles (JSON invalide) — mode journal.")
    return _credentials


def _project_id() -> str | None:
    creds = _load_credentials()
    return settings.FCM_PROJECT_ID or (creds or {}).get("project_id")


def mode() -> str:
    return "fcm" if _load_credentials() and _project_id() else "log"


async def _get_access_token(client: httpx.AsyncClient) -> str:
    """Jeton OAuth2 du compte de service (JWT signé RS256 échangé chez Google), mis en cache ~1 h."""
    global _access_token
    async with _token_lock:
        if _access_token and _access_token[1] - 60 > time.time():
            return _access_token[0]
        creds = _load_credentials()
        assert creds is not None
        token_uri = creds.get("token_uri", "https://oauth2.googleapis.com/token")
        now = int(time.time())
        assertion = jwt.encode(
            {"iss": creds["client_email"], "scope": FCM_SCOPE, "aud": token_uri, "iat": now, "exp": now + 3600},
            creds["private_key"], algorithm="RS256",
        )
        res = await client.post(token_uri, data={
            "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion,
        })
        res.raise_for_status()
        body = res.json()
        _access_token = (body["access_token"], time.time() + int(body.get("expires_in", 3600)))
        return _access_token[0]


# --- Appareils ------------------------------------------------------------------------

async def register_device(session: AsyncSession, user_id: UUID, *, token: str, platform: str,
                          app_version: str | None, device_name: str | None) -> DeviceToken:
    row = await session.scalar(select(DeviceToken).where(DeviceToken.token == token))
    if row is None:
        row = DeviceToken(user_id=user_id, token=token, platform=platform)
        session.add(row)
    row.user_id = user_id  # téléphone repris par un autre compte : le jeton change de propriétaire
    row.platform = platform
    row.app_version = app_version
    row.device_name = device_name
    row.last_seen_at = func.now()
    await session.commit()
    await session.refresh(row)
    return row


async def tokens_for_users(session: AsyncSession, user_ids: list[UUID]) -> list[tuple[UUID, str, str]]:
    if not user_ids:
        return []
    rows = await session.execute(
        select(DeviceToken.user_id, DeviceToken.token, DeviceToken.platform)
        .where(DeviceToken.user_id.in_(user_ids))
    )
    return [tuple(r) for r in rows.all()]


async def _drop_tokens(tokens: list[str]) -> None:
    from app.database.session import async_session_factory
    async with async_session_factory() as session:
        await session.execute(delete(DeviceToken).where(DeviceToken.token.in_(tokens)))
        await session.commit()
    log.info("push: %d jeton(s) périmé(s) supprimé(s)", len(tokens))


# --- Envoi ----------------------------------------------------------------------------

def _fcm_message(token: str, title: str, body: str, data: dict[str, str], badge: int | None) -> dict:
    aps: dict[str, Any] = {"sound": "default"}
    if badge is not None:
        aps["badge"] = badge
    return {"message": {
        "token": token,
        "notification": {"title": title, "body": body},
        "data": data,
        "android": {
            "priority": "HIGH",
            "notification": {"channel_id": settings.FCM_ANDROID_CHANNEL_ID, "sound": "default"},
        },
        "apns": {"headers": {"apns-priority": "10"}, "payload": {"aps": aps}},
    }}


def _is_dead_token(res: httpx.Response) -> bool:
    if res.status_code == 404:
        return True
    try:
        err = res.json().get("error", {})
    except ValueError:
        return False
    codes = {d.get("errorCode") for d in err.get("details", []) if isinstance(d, dict)}
    if "UNREGISTERED" in codes:
        return True
    return res.status_code == 400 and "registration token" in (err.get("message") or "").lower()


async def send_to_tokens(tokens: list[tuple[UUID, str, str]], *, title: str, body: str,
                         data: dict[str, str], badge: int | None = None) -> int:
    """Envoie la notification à chaque appareil ; renvoie le nombre d'envois acceptés."""
    if not tokens:
        return 0
    data = {k: str(v) for k, v in data.items() if v is not None}
    if mode() == "log":
        for user_id, token, platform in tokens:
            log.info("push[journal] → %s (%s, …%s) : %s — %s %s", user_id, platform, token[-8:], title, body, data)
            if settings.DEBUG:
                OUTBOX.appendleft({
                    "at": datetime.now(timezone.utc), "user_id": user_id, "platform": platform,
                    "token_tail": token[-8:], "title": title, "body": body, "data": data, "badge": badge,
                })
        return len(tokens)

    url = f"https://fcm.googleapis.com/v1/projects/{_project_id()}/messages:send"
    sent, dead = 0, []
    async with httpx.AsyncClient(timeout=10) as client:
        try:
            access = await _get_access_token(client)
        except Exception:
            log.exception("push: authentification FCM impossible")
            return 0
        for _user_id, token, _platform in tokens:
            try:
                res = await client.post(url, json=_fcm_message(token, title, body, data, badge),
                                        headers={"Authorization": f"Bearer {access}"})
            except httpx.HTTPError:
                log.warning("push: FCM injoignable", exc_info=True)
                continue
            if res.is_success:
                sent += 1
            elif _is_dead_token(res):
                dead.append(token)
            else:
                log.warning("push: refus FCM %s : %s", res.status_code, res.text[:300])
    if dead:
        await _drop_tokens(dead)
    return sent


# --- Déclencheurs (événements de session) ----------------------------------------------

def silence(session: AsyncSession | Session, order_id: UUID) -> None:
    """Pas de notification de statut pour cette commande dans la transaction en cours
    (changement fait par le client lui-même : il n'a pas besoin d'en être prévenu)."""
    sync = session.sync_session if isinstance(session, AsyncSession) else session
    sync.info.setdefault(_SILENCED_KEY, set()).add(order_id)


def _new_value(obj, attr: str):
    hist = inspect(obj).attrs[attr].history
    return hist.added[0] if hist.has_changes() and hist.added else None


def _after_flush(session: Session, _ctx) -> None:
    events = session.info.setdefault(_EVENTS_KEY, [])
    for obj in session.new:
        if isinstance(obj, ConversationMessage) and obj.sender_role == "admin":
            events.append({
                "type": "message", "message_id": obj.id, "conversation_id": obj.conversation_id,
                "order_id": obj.order_id, "kind": obj.kind, "body": obj.body,
            })
    for obj in session.dirty:
        if not isinstance(obj, CatalogueOrder):
            continue
        status = _new_value(obj, "status")
        if isinstance(status, str) and status in ORDER_STATUS_TEXT:
            events.append({"type": "order_status", "order_id": obj.id, "status": status})
        if _new_value(obj, "payment_status") == "paid":
            events.append({"type": "payment", "order_id": obj.id})


def _after_commit(session: Session) -> None:
    events = session.info.pop(_EVENTS_KEY, None)
    silenced = session.info.pop(_SILENCED_KEY, set())
    if not events:
        return
    with_message = {e["order_id"] for e in events if e["type"] == "message" and e["order_id"]}
    kept = [
        e for e in events
        if e["type"] == "message"
        or (e["order_id"] not in silenced and not (e["type"] == "order_status" and e["order_id"] in with_message))
    ]
    if not kept:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return  # session synchrone hors boucle (scripts) : pas de notification
    task = loop.create_task(_dispatch(kept))
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)


def _after_rollback(session: Session) -> None:
    session.info.pop(_EVENTS_KEY, None)
    session.info.pop(_SILENCED_KEY, None)


_installed = False


def install() -> None:
    """Branche les déclencheurs sur toutes les sessions (appelé au démarrage de l'API)."""
    global _installed
    if _installed:
        return
    event.listen(Session, "after_flush", _after_flush)
    event.listen(Session, "after_commit", _after_commit)
    event.listen(Session, "after_soft_rollback", lambda s, _prev: _after_rollback(s))
    _installed = True


# --- Contenu des notifications --------------------------------------------------------

ORDER_STATUS_TEXT = {
    "confirmed": ("Commande confirmée", "Votre commande {n} est confirmée : nous la préparons."),
    "shipped": ("Commande expédiée", "Votre commande {n} est en route."),
    "ready": ("Commande prête au retrait", "Votre commande {n} vous attend au point de retrait."),
    "delivered": ("Commande livrée", "Votre commande {n} est livrée. Donnez-nous votre avis !"),
    "cancelled": ("Commande annulée", "Votre commande {n} a été annulée."),
}


def _excerpt(text: str, limit: int = 180) -> str:
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    out = " · ".join(lines[:2]) if lines else ""
    return out if len(out) <= limit else out[: limit - 1].rstrip() + "…"


def order_route(order_id) -> str:
    return f"/boutique/commandes/{order_id}"


async def _client_users(session: AsyncSession, client_id: UUID) -> list[UUID]:
    rows = await session.scalars(
        select(User.id).where(User.client_id == client_id, User.role == "client", User.is_active.is_(True))
    )
    return list(rows.all())


async def _unread(session: AsyncSession, conv: Conversation | None) -> int | None:
    if conv is None:
        return None
    q = select(func.count()).select_from(ConversationMessage).where(
        ConversationMessage.conversation_id == conv.id, ConversationMessage.sender_role == "admin",
    )
    if conv.client_last_read_at is not None:
        q = q.where(ConversationMessage.created_at > conv.client_last_read_at)
    return int(await session.scalar(q) or 0)


async def _dispatch(events: list[dict]) -> None:
    from app.database.session import async_session_factory
    try:
        async with async_session_factory() as session:
            for ev in events:
                await _dispatch_one(session, ev)
    except Exception:
        log.exception("push: échec de l'envoi des notifications")


async def _dispatch_one(session: AsyncSession, ev: dict) -> None:
    order = await session.get(CatalogueOrder, ev["order_id"]) if ev.get("order_id") else None
    if ev["type"] == "message":
        conv = await session.get(Conversation, ev["conversation_id"])
        if conv is None:
            return
        client_id = conv.client_id
        if ev["kind"] == "offer":
            title = "Nouvelle offre de prix"
        elif ev["kind"] == "invoice":
            title = f"Facture mise à jour — {order.order_number}" if order else "Facture mise à jour"
        elif order is not None:
            title = f"Commande {order.order_number}"
        else:
            title = "Allô Kickas vous a répondu"
        body = _excerpt(ev["body"]) or "Nouveau message"
        data = {
            "type": "message", "kind": ev["kind"], "message_id": ev["message_id"],
            "conversation_id": conv.id, "order_id": ev.get("order_id"),
            "route": order_route(order.id) if order else "/boutique/messages",
        }
    else:
        if order is None:
            return
        client_id = order.client_id
        conv = await session.scalar(select(Conversation).where(Conversation.client_id == client_id))
        n = order.order_number
        if ev["type"] == "payment":
            title, body = "Paiement reçu", f"Nous avons bien reçu le paiement de la commande {n}."
        else:
            title, body = ORDER_STATUS_TEXT[ev["status"]]
            if ev["status"] == "delivered" and order.fulfillment == "pickup":
                title = "Commande retirée"
                body = f"Votre commande {n} a été retirée. Donnez-nous votre avis !"
            body = body.format(n=n)
        data = {
            "type": ev["type"], "order_id": order.id, "status": order.status,
            "conversation_id": conv.id if conv else None, "route": order_route(order.id),
        }
    users = await _client_users(session, client_id)
    # Boîte de notifications : enregistrée même sans téléphone (consultable dans l'application).
    clean = {k: str(v) for k, v in data.items() if v is not None}
    for uid in users:
        session.add(Notification(
            user_id=uid, type=ev["type"], title=title[:200], body=body,
            route=clean.get("route"), data=clean,
        ))
    if users:
        await session.commit()
    tokens = await tokens_for_users(session, users)
    if tokens:
        await send_to_tokens(tokens, title=title, body=body, data=data, badge=await _unread(session, conv))
