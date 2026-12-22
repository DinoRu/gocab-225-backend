"""Photos des modèles de véhicules et logos des marques (vitrine de la boutique)."""
import uuid
from uuid import UUID

from fastapi import UploadFile
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import storage
from app.core.exceptions import NotFoundError
from app.models.vehicle_brand import VehicleBrand
from app.models.vehicle_model import VehicleModel
from app.services.catalogue_images import process_image


def model_keys(photo_id: UUID) -> tuple[str, str]:
    return f"vehicles/models/{photo_id}.jpg", f"vehicles/models/{photo_id}_thumb.jpg"


def logo_key(logo_id: UUID) -> str:
    return f"vehicles/brands/{logo_id}.jpg"


class VehicleMediaService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _model(self, model_id: UUID) -> VehicleModel:
        m = await self.session.get(VehicleModel, model_id)
        if m is None:
            raise NotFoundError("Modèle introuvable.")
        return m

    async def _brand(self, brand_id: UUID) -> VehicleBrand:
        b = await self.session.get(VehicleBrand, brand_id)
        if b is None:
            raise NotFoundError("Marque introuvable.")
        return b

    async def set_model_photo(
        self,
        model_id: UUID,
        file: UploadFile,
        *,
        credit: str | None = None,
        source_url: str | None = None,
    ) -> VehicleModel:
        m = await self._model(model_id)
        img = await run_in_threadpool(process_image, await file.read())
        new_id, old_id = uuid.uuid4(), m.photo_id
        key, thumb = model_keys(new_id)
        await storage.put_object(key, img.data, img.content_type)
        await storage.put_object(thumb, img.thumbnail, img.content_type)
        m.photo_id = new_id
        m.photo_credit, m.photo_source_url = credit, source_url
        try:
            await self.session.commit()
        except BaseException:
            await self.session.rollback()
            await storage.delete_objects([key, thumb])
            raise
        if old_id:
            await storage.delete_objects(list(model_keys(old_id)))
        await self.session.refresh(m)
        return m

    async def delete_model_photo(self, model_id: UUID) -> VehicleModel:
        m = await self._model(model_id)
        old_id, m.photo_id = m.photo_id, None
        m.photo_credit = m.photo_source_url = None
        await self.session.commit()
        if old_id:
            await storage.delete_objects(list(model_keys(old_id)))
        await self.session.refresh(m)
        return m

    async def set_brand_logo(self, brand_id: UUID, file: UploadFile) -> VehicleBrand:
        b = await self._brand(brand_id)
        img = await run_in_threadpool(process_image, await file.read())
        new_id, old_id = uuid.uuid4(), b.logo_id
        await storage.put_object(logo_key(new_id), img.thumbnail, img.content_type)
        b.logo_id = new_id
        try:
            await self.session.commit()
        except BaseException:
            await self.session.rollback()
            await storage.delete_objects([logo_key(new_id)])
            raise
        if old_id:
            await storage.delete_objects([logo_key(old_id)])
        await self.session.refresh(b)
        return b

    async def delete_brand_logo(self, brand_id: UUID) -> VehicleBrand:
        b = await self._brand(brand_id)
        old_id, b.logo_id = b.logo_id, None
        await self.session.commit()
        if old_id:
            await storage.delete_objects([logo_key(old_id)])
        await self.session.refresh(b)
        return b

    async def model_photo_location(self, photo_id: UUID, *, thumbnail: bool) -> str:
        if await self.session.scalar(select(VehicleModel.id).where(VehicleModel.photo_id == photo_id)) is None:
            raise NotFoundError("Photo introuvable.")
        key, thumb = model_keys(photo_id)
        return storage.public_url(thumb if thumbnail else key)

    async def brand_logo_location(self, logo_id: UUID) -> str:
        if await self.session.scalar(select(VehicleBrand.id).where(VehicleBrand.logo_id == logo_id)) is None:
            raise NotFoundError("Logo introuvable.")
        return storage.public_url(logo_key(logo_id))
