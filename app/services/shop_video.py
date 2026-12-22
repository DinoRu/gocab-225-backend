"""Vidéos de la boutique : publication (admin), fil vertical, j'aime et audience (clients)."""
import uuid
from datetime import datetime
from uuid import UUID

from fastapi import UploadFile
from sqlalchemy import and_, case, exists, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core import storage
from app.core.config import settings
from app.core.exceptions import BusinessRuleError, NotFoundError
from app.models.catalogue import CatalogueFitment, CatalogueItem
from app.models.client_account import ClientVehicle
from app.models.shop_video import ShopVideo, ShopVideoEvent
from app.models.user import User
from app.models.vehicle_model import VehicleModel
from app.schemas.shop_video import VideoUpdate
from app.services.shop import ShopService, _thumb, serialize_product, utcnow
from app.services.shop_status import attributed_orders, process_media

MAX_SECONDS = 60
_EVENT_COLUMNS = {"view": "viewed_at", "complete": "completed_at", "click": "clicked_at", "share": "shared_at"}
_NO_STATS = {"views": 0, "completed": 0, "likes": 0, "clicks": 0, "shares": 0, "orders": 0}


def _base(video: ShopVideo) -> dict:
    url = f"{settings.API_V1_PREFIX}/shop/media/videos/{video.id}"
    return {
        "id": video.id, "title": video.title, "caption": video.caption,
        "media_url": url, "poster_url": f"{url}/poster", "thumbnail_url": f"{url}/thumbnail",
        "width": video.width, "height": video.height,
        "duration_ms": video.duration_ms, "size_bytes": video.size_bytes,
    }


def _with_item(stmt):
    item = selectinload(ShopVideo.item)
    return stmt.options(
        item.selectinload(CatalogueItem.fitments)
        .selectinload(CatalogueFitment.vehicle_model).selectinload(VehicleModel.brand),
        item.selectinload(CatalogueItem.photos),
    )


class ShopVideoService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _get(self, video_id: UUID) -> ShopVideo:
        video = await self.session.scalar(
            _with_item(select(ShopVideo).where(ShopVideo.id == video_id))
            .execution_options(populate_existing=True)
        )
        if video is None:
            raise NotFoundError("Vidéo introuvable.")
        return video

    # --- administration ----------------------------------------------------

    async def list_all(self) -> list[dict]:
        rows = (await self.session.scalars(
            _with_item(select(ShopVideo)).order_by(ShopVideo.created_at.desc()).limit(300)
        )).all()
        stats = await self._stats([v.id for v in rows])
        return [self._admin(v, stats) for v in rows]

    def _admin(self, v: ShopVideo, stats: dict) -> dict:
        return {
            **_base(v), "is_published": v.is_published, "published_at": v.published_at, "created_at": v.created_at,
            "item": None if v.item is None else {
                "id": v.item.id, "reference": v.item.reference, "designation": v.item.designation,
                "thumbnail_url": _thumb(v.item), "is_published": v.item.is_published,
            },
            "stats": stats.get(v.id, _NO_STATS),
        }

    async def _stats(self, ids: list[UUID]) -> dict[UUID, dict]:
        if not ids:
            return {}
        e = ShopVideoEvent
        orders = await attributed_orders(self.session, e, e.video_id, ShopVideo, ids)
        return {
            r.video_id: {"views": r.views, "completed": r.completed, "likes": r.likes, "clicks": r.clicks,
                         "shares": r.shares, "orders": orders.get(r.video_id, 0)}
            for r in await self.session.execute(
                select(e.video_id, func.count(e.viewed_at).label("views"),
                       func.count(e.completed_at).label("completed"), func.count(e.liked_at).label("likes"),
                       func.count(e.clicked_at).label("clicks"), func.count(e.shared_at).label("shares"))
                .where(e.video_id.in_(ids)).group_by(e.video_id)
            )
        }

    async def _values(self, data: VideoUpdate, *, current: ShopVideo | None = None) -> dict:
        title = " ".join(data.title.split())
        if not title:
            raise BusinessRuleError("Donnez un titre à la vidéo.")
        if data.item_id is not None and (current is None or data.item_id != current.item_id):
            item = await self.session.get(CatalogueItem, data.item_id)
            if item is None:
                raise NotFoundError("Pièce introuvable dans le catalogue.")
            if not item.is_published:
                raise BusinessRuleError("Cette pièce n'est pas publiée : les clients ne pourraient pas l'ouvrir.")
        return {"title": title, "caption": (data.caption or "").strip() or None,
                "item_id": data.item_id, "is_published": data.is_published}

    async def create(self, data: VideoUpdate, file: UploadFile) -> dict:
        values = await self._values(data)
        media = await process_media(file, max_seconds=MAX_SECONDS, video_only=True)
        base = f"videos/{uuid.uuid4()}"
        keys = {"media_key": f"{base}.mp4", "poster_key": f"{base}_poster.jpg", "thumb_key": f"{base}_thumb.jpg"}
        try:
            await storage.put_object(keys["media_key"], media["data"], "video/mp4")
            await storage.put_object(keys["poster_key"], media["poster"], "image/jpeg")
            await storage.put_object(keys["thumb_key"], media["thumb"], "image/jpeg")
            video = ShopVideo(
                **values, **keys, width=media["width"], height=media["height"], duration_ms=media["duration_ms"],
                size_bytes=len(media["data"]), published_at=utcnow() if data.is_published else None,
            )
            self.session.add(video)
            await self.session.commit()
        except BaseException:
            await self.session.rollback()
            await storage.delete_objects(list(keys.values()))
            raise
        return self._admin(await self._get(video.id), {})

    async def update(self, video_id: UUID, data: VideoUpdate) -> dict:
        video = await self._get(video_id)
        for key, value in (await self._values(data, current=video)).items():
            setattr(video, key, value)
        if video.is_published and video.published_at is None:
            video.published_at = utcnow()
        await self.session.commit()
        return self._admin(await self._get(video_id), await self._stats([video_id]))

    async def delete(self, video_id: UUID) -> None:
        video = await self._get(video_id)
        keys = [video.media_key, video.poster_key, video.thumb_key]
        await self.session.delete(video)
        await self.session.commit()
        await storage.delete_objects(keys)

    # --- boutique ----------------------------------------------------------

    async def feed(
        self, user: User | None, *, since: datetime | None = None, offset: int = 0, limit: int = 8,
        first: UUID | None = None,
    ) -> dict:
        """Une page du fil. Non vues d'abord (celles qui vont aux véhicules du client en tête, puis les plus
        récentes), ensuite les déjà vues, la plus anciennement vue en premier.

        `since` (rendu par la première page) fige l'ordre : ce que le client regarde pendant qu'il défile
        ne décale pas les pages suivantes. `first` : vidéo ouverte depuis un lien ou l'accueil.
        """
        since = since or utcnow()
        user_id, client_id = (user.id, user.client_id) if user is not None else (None, None)
        e = ShopVideoEvent
        seen = and_(e.viewed_at.is_not(None), e.viewed_at < since)
        for_my_car = exists(
            select(CatalogueFitment.id)
            .join(ClientVehicle, ClientVehicle.vehicle_model_id == CatalogueFitment.vehicle_model_id)
            .where(
                CatalogueFitment.item_id == ShopVideo.item_id, ClientVehicle.client_id == client_id,
                # Même règle que la fiche : sans année, ou hors des années de la pièce, rien n'est promis.
                ClientVehicle.year.is_not(None),
                or_(CatalogueFitment.year_from.is_(None), CatalogueFitment.year_from <= ClientVehicle.year),
                or_(CatalogueFitment.year_to.is_(None), CatalogueFitment.year_to >= ClientVehicle.year),
            )
        )
        order = [
            case((seen, 1), else_=0),
            case((seen, e.viewed_at)).asc().nulls_first(),
            for_my_car.desc(), ShopVideo.published_at.desc(), ShopVideo.id,
        ]
        if first is not None:
            order.insert(0, case((ShopVideo.id == first, 0), else_=1))
        rows = (await self.session.execute(
            _with_item(select(ShopVideo, e.liked_at, for_my_car.label("mine")))
            .outerjoin(e, and_(e.video_id == ShopVideo.id, e.user_id == user_id))
            .where(ShopVideo.is_published.is_(True),
                   or_(ShopVideo.published_at <= since, ShopVideo.id == first))
            .order_by(*order).offset(offset).limit(limit + 1)
        )).all()
        page = rows[:limit]
        likes = await self._likes([v.id for v, _, _ in page])
        pro = await ShopService(self.session).is_pro(user) if page else False
        return {
            "items": [{
                **_base(v),
                "product": serialize_product(v.item, pro=pro) if v.item is not None and v.item.is_published else None,
                "for_my_vehicle": mine, "liked": liked_at is not None, "like_count": likes.get(v.id, 0),
            } for v, liked_at, mine in page],
            "since": since, "next_offset": offset + limit if len(rows) > limit else None,
        }

    async def _likes(self, ids: list[UUID]) -> dict[UUID, int]:
        e = ShopVideoEvent
        rows = await self.session.execute(
            select(e.video_id, func.count()).where(e.video_id.in_(ids), e.liked_at.is_not(None)).group_by(e.video_id)
        )
        return {vid: n for vid, n in rows}

    async def _upsert(self, video_id: UUID, user: User, values: dict, *, overwrite: str | None = None) -> None:
        video = await self.session.get(ShopVideo, video_id)
        if video is None or not video.is_published:
            raise NotFoundError("Vidéo introuvable.")
        stmt = insert(ShopVideoEvent).values(video_id=video_id, user_id=user.id, **values)
        await self.session.execute(stmt.on_conflict_do_update(
            constraint="uq_shop_video_events_video_user",
            # La première date est gardée, sauf pour le j'aime, qui s'annule.
            set_={c: stmt.excluded[c] if c == overwrite else func.coalesce(getattr(ShopVideoEvent, c), stmt.excluded[c])
                  for c in values},
        ))
        await self.session.commit()

    async def record(self, video_id: UUID, user: User, kind: str) -> None:
        if user.role != "client":
            return          # l'équipe qui regarde l'aperçu ne compte pas dans l'audience
        now = utcnow()
        await self._upsert(video_id, user, {"viewed_at": now, _EVENT_COLUMNS[kind]: now})

    async def like(self, video_id: UUID, user: User, liked: bool) -> dict:
        if user.role != "client":
            raise BusinessRuleError("Les j'aime sont réservés aux clients.")
        await self._upsert(video_id, user, {"liked_at": utcnow() if liked else None}, overwrite="liked_at")
        return {"liked": liked, "like_count": (await self._likes([video_id])).get(video_id, 0)}

    async def media_location(self, video_id: UUID, kind: str) -> str:
        video = await self.session.get(ShopVideo, video_id)
        if video is None:
            raise NotFoundError("Vidéo introuvable.")
        return storage.public_url(getattr(video, f"{kind}_key"))
