"""Statuts de la boutique : publication (admin), affichage et audience (clients)."""
import tempfile
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from uuid import UUID

from fastapi import UploadFile
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import and_, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core import storage
from app.core.config import settings
from app.core.exceptions import BusinessRuleError, NotFoundError
from app.models.catalogue import CatalogueFitment, CatalogueItem
from app.models.shop import CatalogueOrder, CatalogueOrderItem
from app.models.shop_status import ShopStatus, ShopStatusEvent
from app.models.user import User
from app.models.vehicle_model import VehicleModel
from app.schemas.shop_status import StatusUpdate
from app.services.catalogue_images import MAX_UPLOAD_BYTES, process_image
from app.services.shop import ShopService, _thumb, serialize_product, utcnow
from app.services.status_video import MAX_SECONDS, MAX_VIDEO_BYTES, process_video

DEFAULT_LIFETIME = timedelta(hours=24)
MAX_LIFETIME = timedelta(days=30)
# Une commande est attribuée au statut si le client a cliqué dessus dans les jours précédents.
ATTRIBUTION = timedelta(days=7)
MAX_ACTIVE = 30
_VIDEO_EXT = {".mp4", ".mov", ".m4v", ".webm", ".3gp", ".mkv"}


def _media_url(status: ShopStatus, kind: str = "") -> str:
    return f"{settings.API_V1_PREFIX}/shop/media/statuses/{status.id}{kind}"


def _phase(status: ShopStatus, now: datetime) -> str:
    if status.ends_at <= now:
        return "expired"
    return "scheduled" if status.starts_at > now else "active"


def _base(status: ShopStatus) -> dict:
    return {
        "id": status.id, "title": status.title, "caption": status.caption,
        "media_type": status.media_type, "media_url": _media_url(status),
        "poster_url": _media_url(status, "/poster"), "thumbnail_url": _media_url(status, "/thumbnail"),
        "width": status.width, "height": status.height,
        "duration_ms": status.duration_ms, "size_bytes": status.size_bytes,
        "starts_at": status.starts_at, "ends_at": status.ends_at,
    }


def _with_item(stmt):
    item = selectinload(ShopStatus.item)
    return stmt.options(
        item.selectinload(CatalogueItem.fitments)
        .selectinload(CatalogueFitment.vehicle_model).selectinload(VehicleModel.brand),
        item.selectinload(CatalogueItem.photos),
    )


async def process_media(file: UploadFile, *, max_seconds: int = MAX_SECONDS, video_only: bool = False) -> dict:
    """Reconnaît une photo ou une vidéo et la prépare pour le mobile."""
    is_video = (file.content_type or "").startswith("video/") or \
        Path(file.filename or "").suffix.lower() in _VIDEO_EXT
    if not is_video:
        if video_only:
            raise BusinessRuleError("Envoyez une vidéo (MP4 ou MOV).")
        img = await run_in_threadpool(process_image, await file.read(MAX_UPLOAD_BYTES + 1))
        return {"media_type": "photo", "data": img.data, "content_type": img.content_type,
                "thumb": img.thumbnail, "width": img.width, "height": img.height, "duration_ms": None}
    with tempfile.TemporaryDirectory() as tmp:
        path, size = Path(tmp) / "source", 0
        with path.open("wb") as out:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_VIDEO_BYTES:
                    raise BusinessRuleError("Vidéo trop lourde (200 Mo maximum).")
                out.write(chunk)
        video = await run_in_threadpool(process_video, path, max_seconds)
    img = await run_in_threadpool(process_image, video.poster)
    return {"media_type": "video", "data": video.data, "content_type": "video/mp4",
            "poster": img.data, "thumb": img.thumbnail, "width": img.width, "height": img.height,
            "duration_ms": video.duration_ms}


async def attributed_orders(session: AsyncSession, event, fk, parent, ids: list[UUID]) -> dict[UUID, int]:
    """Commandes de la pièce d'un statut ou d'une vidéo, passées par un client dans les 7 jours après son clic."""
    rows = await session.execute(
        select(fk, func.count(CatalogueOrder.id.distinct()))
        .join(parent, parent.id == fk)
        .join(CatalogueOrder, and_(
            CatalogueOrder.user_id == event.user_id,
            CatalogueOrder.created_at >= event.clicked_at,
            CatalogueOrder.created_at <= event.clicked_at + ATTRIBUTION,
            CatalogueOrder.status.not_in(("offered", "cancelled")),
        ))
        .join(CatalogueOrderItem, and_(
            CatalogueOrderItem.order_id == CatalogueOrder.id,
            CatalogueOrderItem.item_id == parent.item_id,
        ))
        .where(fk.in_(ids)).group_by(fk)
    )
    return {pid: n for pid, n in rows}


class ShopStatusService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _get(self, status_id: UUID) -> ShopStatus:
        status = await self.session.scalar(
            _with_item(select(ShopStatus).where(ShopStatus.id == status_id))
            .execution_options(populate_existing=True)
        )
        if status is None:
            raise NotFoundError("Statut introuvable.")
        return status

    # --- administration ----------------------------------------------------

    async def list_all(self) -> list[dict]:
        rows = (await self.session.scalars(
            _with_item(select(ShopStatus)).order_by(ShopStatus.starts_at.desc()).limit(200)
        )).all()
        stats = await self._stats([s.id for s in rows])
        now = utcnow()
        return [self._admin(s, stats, now) for s in rows]

    def _admin(self, s: ShopStatus, stats: dict, now: datetime) -> dict:
        return {
            **_base(s), "action": s.action, "phase": _phase(s, now), "created_at": s.created_at,
            "item": None if s.item is None else {
                "id": s.item.id, "reference": s.item.reference, "designation": s.item.designation,
                "thumbnail_url": _thumb(s.item), "is_published": s.item.is_published,
            },
            "stats": stats.get(s.id, {"views": 0, "clicks": 0, "shares": 0, "orders": 0}),
        }

    async def _stats(self, ids: list[UUID]) -> dict[UUID, dict]:
        if not ids:
            return {}
        e = ShopStatusEvent
        out = {
            r.status_id: {"views": r.views, "clicks": r.clicks, "shares": r.shares, "orders": 0}
            for r in await self.session.execute(
                select(e.status_id, func.count(e.viewed_at).label("views"),
                       func.count(e.clicked_at).label("clicks"), func.count(e.shared_at).label("shares"))
                .where(e.status_id.in_(ids)).group_by(e.status_id)
            )
        }
        for sid, n in (await attributed_orders(self.session, e, e.status_id, ShopStatus, ids)).items():
            out[sid]["orders"] = n
        return out

    async def _values(self, data: StatusUpdate, *, current: ShopStatus | None = None) -> dict:
        title = " ".join(data.title.split())
        if not title:
            raise BusinessRuleError("Donnez un titre au statut (affiché sous la bulle).")
        if data.action in ("product", "cart") and data.item_id is None:
            raise BusinessRuleError("Choisissez la pièce vers laquelle mène le bouton.")
        if data.item_id is not None and (current is None or data.item_id != current.item_id):
            item = await self.session.get(CatalogueItem, data.item_id)
            if item is None:
                raise NotFoundError("Pièce introuvable dans le catalogue.")
            if not item.is_published:
                raise BusinessRuleError("Cette pièce n'est pas publiée : les clients ne pourraient pas l'ouvrir.")
        starts = data.starts_at or (current.starts_at if current else utcnow())
        ends = data.ends_at or starts + DEFAULT_LIFETIME
        if ends <= starts:
            raise BusinessRuleError("La fin doit être après le début.")
        if ends - starts > MAX_LIFETIME:
            raise BusinessRuleError("Un statut reste affiché 30 jours au maximum.")
        return {
            "title": title, "caption": (data.caption or "").strip() or None,
            "action": data.action, "item_id": data.item_id, "starts_at": starts, "ends_at": ends,
        }

    async def create(self, data: StatusUpdate, file: UploadFile) -> dict:
        values = await self._values(data)
        if data.ends_at and data.ends_at <= utcnow():
            raise BusinessRuleError("La date de fin est déjà passée.")
        media = await process_media(file)
        base = f"statuses/{uuid.uuid4()}"
        ext = "mp4" if media["media_type"] == "video" else "jpg"
        keys = {"media_key": f"{base}.{ext}", "poster_key": f"{base}_poster.jpg", "thumb_key": f"{base}_thumb.jpg"}
        if ext == "jpg":
            keys["poster_key"] = keys["media_key"]
        try:
            await storage.put_object(keys["media_key"], media["data"], media["content_type"])
            if ext == "mp4":
                await storage.put_object(keys["poster_key"], media["poster"], "image/jpeg")
            await storage.put_object(keys["thumb_key"], media["thumb"], "image/jpeg")
            status = ShopStatus(
                **values, **keys, media_type=media["media_type"], width=media["width"], height=media["height"],
                duration_ms=media["duration_ms"], size_bytes=len(media["data"]),
            )
            if data.starts_at is None and data.ends_at is None:
                # « Tout de suite, 24 h » : compté après la conversion de la vidéo.
                status.starts_at = utcnow()
                status.ends_at = status.starts_at + DEFAULT_LIFETIME
            self.session.add(status)
            await self.session.commit()
        except BaseException:
            await self.session.rollback()
            await storage.delete_objects(list(set(keys.values())))
            raise
        return self._admin(await self._get(status.id), {}, utcnow())

    async def update(self, status_id: UUID, data: StatusUpdate) -> dict:
        status = await self._get(status_id)
        for key, value in (await self._values(data, current=status)).items():
            setattr(status, key, value)
        await self.session.commit()
        return self._admin(await self._get(status_id), await self._stats([status_id]), utcnow())

    async def stop(self, status_id: UUID) -> dict:
        """Retire tout de suite un statut en ligne ; ses chiffres restent consultables."""
        status, now = await self._get(status_id), utcnow()
        if _phase(status, now) != "active":
            raise BusinessRuleError("Ce statut n'est pas en ligne.")
        status.ends_at = max(now, status.starts_at + timedelta(seconds=1))
        await self.session.commit()
        return self._admin(await self._get(status_id), await self._stats([status_id]), utcnow())

    async def delete(self, status_id: UUID) -> None:
        status = await self._get(status_id)
        keys = {status.media_key, status.poster_key, status.thumb_key}
        await self.session.delete(status)
        await self.session.commit()
        await storage.delete_objects(list(keys))

    # --- boutique ----------------------------------------------------------

    async def list_active(self, user: User | None) -> list[dict]:
        now = utcnow()
        rows = (await self.session.scalars(
            _with_item(select(ShopStatus).where(ShopStatus.starts_at <= now, ShopStatus.ends_at > now))
            .order_by(ShopStatus.starts_at.desc()).limit(MAX_ACTIVE)
        )).all()
        if not rows:
            return []
        seen = set() if user is None else set(await self.session.scalars(
            select(ShopStatusEvent.status_id).where(
                ShopStatusEvent.user_id == user.id, ShopStatusEvent.viewed_at.is_not(None),
                ShopStatusEvent.status_id.in_([s.id for s in rows]),
            )
        ))
        pro = await ShopService(self.session).is_pro(user)
        out = []
        for s in rows:
            product = serialize_product(s.item, pro=pro) if s.item is not None and s.item.is_published else None
            action = s.action
            # Pièce retirée du catalogue depuis : plus de bouton qui mènerait à une erreur.
            if action in ("product", "cart") and product is None:
                action = "none"
            elif action == "cart" and not product["orderable"]:
                action = "product"
            out.append({**_base(s), "action": action, "product": product, "seen": s.id in seen})
        # Les nouveautés d'abord, comme dans une messagerie (tri stable : les plus récents en tête).
        return sorted(out, key=lambda x: x["seen"])

    async def record(self, status_id: UUID, user: User, kind: str) -> None:
        if user.role != "client":
            return          # l'équipe qui regarde l'aperçu ne compte pas dans l'audience
        if await self.session.get(ShopStatus, status_id) is None:
            raise NotFoundError("Statut introuvable.")
        now = utcnow()
        values = {"viewed_at": now}          # cliquer ou partager, c'est aussi avoir vu
        if kind != "view":
            values["clicked_at" if kind == "click" else "shared_at"] = now
        stmt = insert(ShopStatusEvent).values(status_id=status_id, user_id=user.id, **values)
        await self.session.execute(stmt.on_conflict_do_update(
            constraint="uq_shop_status_events_status_user",
            set_={c: func.coalesce(getattr(ShopStatusEvent, c), stmt.excluded[c]) for c in values},
        ))
        await self.session.commit()

    async def media_location(self, status_id: UUID, kind: str) -> str:
        status = await self.session.get(ShopStatus, status_id)
        if status is None:
            raise NotFoundError("Statut introuvable.")
        return storage.public_url(getattr(status, f"{kind}_key"))
