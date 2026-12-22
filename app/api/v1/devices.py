"""Application mobile : enregistrement des téléphones pour les notifications push (FCM)."""
from fastapi import APIRouter, Query, status
from sqlalchemy import select

from app.api.auth_deps import CurrentUserDep
from app.api.deps import SessionDep
from app.core.config import settings
from app.core.exceptions import NotFoundError
from app.models.device import DeviceToken
from app.schemas.device import DeviceRead, DeviceRegister, PushOutboxEntry, PushTestResult
from app.services import push

router = APIRouter(prefix="/devices", tags=["application mobile — notifications"])


@router.post("", response_model=DeviceRead)
async def register_device(payload: DeviceRegister, session: SessionDep, user: CurrentUserDep):
    """Enregistre (ou rafraîchit) le jeton FCM du téléphone pour l'utilisateur connecté.

    À appeler après la connexion, à chaque ouverture de l'application et dans
    `FirebaseMessaging.onTokenRefresh`. Idempotent : un jeton déjà connu est mis à jour
    (et rattaché à cet utilisateur s'il appartenait à un autre compte).
    """
    return await push.register_device(
        session, user.id, token=payload.token, platform=payload.platform,
        app_version=payload.app_version, device_name=payload.device_name,
    )


@router.get("", response_model=list[DeviceRead])
async def my_devices(session: SessionDep, user: CurrentUserDep):
    """Téléphones enregistrés pour l'utilisateur connecté."""
    rows = await session.scalars(
        select(DeviceToken).where(DeviceToken.user_id == user.id).order_by(DeviceToken.last_seen_at.desc())
    )
    return rows.all()


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def unregister_device(
    session: SessionDep, user: CurrentUserDep,
    token: str = Query(min_length=20, max_length=512, description="Jeton FCM du téléphone"),
):
    """Désinscrit le téléphone (à appeler AVANT la déconnexion, tant que le jeton d'accès est valide)."""
    row = await session.scalar(
        select(DeviceToken).where(DeviceToken.token == token, DeviceToken.user_id == user.id)
    )
    if row is None:
        raise NotFoundError("Appareil introuvable.")
    await session.delete(row)
    await session.commit()


@router.post("/test", response_model=PushTestResult)
async def send_test_push(session: SessionDep, user: CurrentUserDep):
    """Envoie une notification de test à tous les téléphones de l'utilisateur connecté."""
    tokens = await push.tokens_for_users(session, [user.id])
    sent = await push.send_to_tokens(
        tokens, title="Kickas", body="Les notifications fonctionnent sur ce téléphone.",
        data={"type": "test", "route": "/boutique"},
    )
    return PushTestResult(devices=len(tokens), sent=sent, mode=push.mode())


@router.get("/outbox", response_model=list[PushOutboxEntry])
async def push_outbox(user: CurrentUserDep):
    """Mode journal (FCM non configuré, DEBUG uniquement) : dernières notifications « envoyées »
    à l'utilisateur connecté, pour développer l'application sans projet Firebase."""
    if not settings.DEBUG:
        raise NotFoundError("Indisponible.")
    return [e for e in push.OUTBOX if e["user_id"] == user.id]
