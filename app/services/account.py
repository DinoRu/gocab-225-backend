"""Espace « Mon compte » des clients boutique : profil, mot de passe, véhicules, adresses."""
import re
import uuid
from decimal import Decimal
from uuid import UUID

from fastapi import UploadFile
from fastapi.concurrency import run_in_threadpool

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import storage
from app.core.config import settings
from app.core.db import constraint_name
from app.core.exceptions import BusinessRuleError, ConflictError, NotFoundError
from app.core.security import hash_password, verify_password
from app.core.tax import vat_amount
from app.models.client_account import ClientAddress, ClientVehicle, ClientVehiclePhoto
from app.models.sales import SalesClient
from app.models.shop import CatalogueOrder, CatalogueOrderItem
from app.models.user import User
from app.models.vehicle_model import VehicleModel
from app.repositories.refresh_token import RefreshTokenRepository
from app.services.catalogue_images import process_avatar, process_image
from app.services.messaging import MessagingService

MAX_VEHICLES = 20
MAX_ADDRESSES = 10
MAX_VEHICLE_PHOTOS = 6
_MEDIA = f"{settings.API_V1_PREFIX}/shop/media"


def avatar_key(avatar_id: UUID) -> str:
    return f"accounts/avatars/{avatar_id}.jpg"


def serialize_vehicle_photo(p: ClientVehiclePhoto) -> dict:
    base = f"{_MEDIA}/vehicle-photos/{p.id}"
    return {"id": p.id, "url": base, "thumbnail_url": f"{base}/thumbnail"}


def _clean(v: str | None) -> str | None:
    if v is None:
        return None
    v = " ".join(v.split())
    return v or None


def serialize_vehicle(v: ClientVehicle) -> dict:
    m = v.model
    return {
        "id": v.id, "vehicle_model_id": v.vehicle_model_id,
        "model_name": m.name if m else (v.custom_model or ""),
        "brand_id": m.brand_id if m else None,
        "brand_name": (m.brand.name if m.brand else None) if m else v.custom_brand,
        "is_custom": m is None,
        "year": v.year, "engine": v.engine, "vin": v.vin, "plate": v.plate,
        "nickname": v.nickname, "is_default": v.is_default, "created_at": v.created_at,
        "photos": [serialize_vehicle_photo(p) for p in v.photos],
    }


def format_address(a: ClientAddress) -> str:
    """Adresse sur plusieurs lignes, figée sur la commande."""
    lines = [a.recipient, a.area + (f", {a.city}" if a.city else "")]
    if a.details:
        lines.append(a.details)
    return "\n".join(lines)


from app.services.pro_accounts import serialize_pro  # noqa: E402


class AccountService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def _client_id(user: User) -> UUID:
        if user.client_id is None:
            raise BusinessRuleError("Votre compte n'est rattaché à aucune fiche client.")
        return user.client_id

    # --- profil -----------------------------------------------------------------

    async def _stats(self, user: User, client_id: UUID) -> dict:
        counts = dict((await self.session.execute(
            select(CatalogueOrder.status, func.count()).where(CatalogueOrder.client_id == client_id)
            .group_by(CatalogueOrder.status)
        )).all())
        spent = Decimal("0")
        rows = await self.session.execute(
            select(CatalogueOrder.vat_applicable,
                   func.coalesce(func.sum(CatalogueOrderItem.unit_price * CatalogueOrderItem.quantity), 0))
            .join(CatalogueOrderItem, CatalogueOrderItem.order_id == CatalogueOrder.id)
            .where(CatalogueOrder.client_id == client_id, CatalogueOrder.status.notin_(("cancelled", "offered")))
            .group_by(CatalogueOrder.vat_applicable)
        )
        for vat, ht in rows.all():
            ht = Decimal(ht)
            spent += ht + (vat_amount(ht) if vat else Decimal("0"))
        last = await self.session.scalar(
            select(func.max(CatalogueOrder.created_at)).where(CatalogueOrder.client_id == client_id)
        )
        n_veh = await self.session.scalar(
            select(func.count()).select_from(ClientVehicle).where(ClientVehicle.client_id == client_id))
        n_addr = await self.session.scalar(
            select(func.count()).select_from(ClientAddress).where(ClientAddress.client_id == client_id))
        unread = await MessagingService(self.session).unread_total("client", client_id=client_id)
        return {
            "orders_total": sum(n for s, n in counts.items() if s != "offered"),
            "orders_in_progress": sum(counts.get(s, 0) for s in ("pending", "confirmed", "shipped", "ready")),
            "orders_delivered": counts.get("delivered", 0),
            "total_spent": spent, "unread_messages": unread,
            "vehicles": n_veh or 0, "addresses": n_addr or 0, "last_order_at": last,
        }

    async def profile(self, user: User) -> dict:
        cid = self._client_id(user)
        c = await self.session.get(SalesClient, cid)
        return {
            "id": user.id, "username": user.username, "full_name": user.full_name,
            "avatar_url": user.avatar_url, "member_since": user.created_at,
            "client": {
                "id": c.id, "name": c.name, "contact_name": c.contact_name, "phone": c.phone,
                "email": c.email, "address": c.address, "ncc": c.ncc,
            },
            "stats": await self._stats(user, cid),
            "pro": serialize_pro(c),
        }

    async def update_profile(self, user: User, data: dict) -> dict:
        cid = self._client_id(user)
        c = await self.session.get(SalesClient, cid)
        if "full_name" in data:
            user.full_name = _clean(data["full_name"])
        if data.get("company_name"):
            c.name = _clean(data["company_name"])
        if "email" in data and data["email"]:
            email = data["email"].strip()
            if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
                raise BusinessRuleError("Adresse e-mail invalide.")
        for f in ("contact_name", "phone", "email", "ncc", "address"):
            if f in data:
                setattr(c, f, _clean(data[f]))
        if not c.phone:
            raise BusinessRuleError("Le téléphone est obligatoire.")
        try:
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            if constraint_name(exc) == "uq_sales_clients_name":
                raise ConflictError("Ce nom est déjà utilisé par un autre client.") from exc
            raise
        await self.session.refresh(user)
        return await self.profile(user)

    async def set_avatar(self, user: User, file: UploadFile) -> dict:
        self._client_id(user)
        data = await run_in_threadpool(process_avatar, await file.read())
        new_id, old_id = uuid.uuid4(), user.avatar_id
        await storage.put_object(avatar_key(new_id), data, "image/jpeg")
        user.avatar_id = new_id
        try:
            await self.session.commit()
        except BaseException:
            await self.session.rollback()
            await storage.delete_objects([avatar_key(new_id)])
            raise
        if old_id:
            await storage.delete_objects([avatar_key(old_id)])
        return await self.profile(user)

    async def remove_avatar(self, user: User) -> dict:
        old_id = user.avatar_id
        user.avatar_id = None
        await self.session.commit()
        if old_id:
            await storage.delete_objects([avatar_key(old_id)])
        return await self.profile(user)

    async def avatar_location(self, avatar_id: UUID) -> str:
        exists = await self.session.scalar(select(User.id).where(User.avatar_id == avatar_id))
        if exists is None:
            raise NotFoundError("Photo introuvable.")
        return storage.public_url(avatar_key(avatar_id))

    async def change_password(self, user: User, current: str, new: str) -> None:
        if not verify_password(current, user.password_hash):
            raise BusinessRuleError("Mot de passe actuel incorrect.")
        if current == new:
            raise BusinessRuleError("Le nouveau mot de passe doit être différent de l'actuel.")
        user.password_hash = hash_password(new)
        # Déconnecte les autres appareils : leurs jetons de rafraîchissement sont révoqués.
        await RefreshTokenRepository(self.session).revoke_all_for_user(user.id)
        await self.session.commit()

    async def delete_account(self, user: User, password: str) -> None:
        """Suppression du compte demandée par le client (exigée par l'App Store et Google Play).

        Supprimés : l'identifiant de connexion, la photo de profil, les appareils (notifications),
        les notifications, le panier ; et, si personne d'autre n'utilise la fiche client, le garage
        et les adresses. Conservés : commandes et factures (obligation comptable), qui ne sont plus
        rattachées à l'utilisateur. Refusée tant qu'une commande est en cours.
        """
        if not verify_password(password, user.password_hash):
            raise BusinessRuleError("Mot de passe incorrect.")
        in_progress = await self.session.scalar(
            select(func.count()).select_from(CatalogueOrder).where(
                CatalogueOrder.client_id == user.client_id,
                CatalogueOrder.status.in_(("pending", "confirmed", "shipped", "ready")),
            )
        )
        if in_progress:
            raise BusinessRuleError(
                "Une commande est en cours : attendez sa livraison (ou annulez-la) avant de supprimer votre compte."
            )
        keys: list[str] = [avatar_key(user.avatar_id)] if user.avatar_id else []
        other_users = await self.session.scalar(
            select(func.count()).select_from(User).where(User.client_id == user.client_id, User.id != user.id)
        )
        if user.client_id is not None and not other_users:
            vehicles = (await self.session.scalars(
                select(ClientVehicle).where(ClientVehicle.client_id == user.client_id)
            )).all()
            for v in vehicles:
                keys += [k for p in v.photos for k in (p.storage_key, p.thumbnail_key)]
                await self.session.delete(v)
            for a in (await self.session.scalars(
                select(ClientAddress).where(ClientAddress.client_id == user.client_id)
            )).all():
                await self.session.delete(a)
        client_id = user.client_id
        # Appareils, notifications, panier, jetons : supprimés avec l'utilisateur (ON DELETE CASCADE).
        await self.session.delete(user)
        await self.session.flush()
        if client_id is not None and not other_users:
            # Fiche client sans aucun achat : supprimée aussi. Avec des commandes ou factures, la base
            # refuse (RESTRICT) et la fiche est gardée pour la comptabilité.
            try:
                async with self.session.begin_nested():
                    await self.session.execute(delete(SalesClient).where(SalesClient.id == client_id))
            except IntegrityError:
                pass
        await self.session.commit()
        if keys:
            await storage.delete_objects(keys)

    # --- défaut unique ----------------------------------------------------------------

    async def _unset_default(self, model, client_id: UUID, keep: UUID | None) -> None:
        stmt = update(model).where(model.client_id == client_id, model.is_default.is_(True))
        if keep is not None:
            stmt = stmt.where(model.id != keep)
        await self.session.execute(stmt.values(is_default=False))

    async def _ensure_default(self, model, client_id: UUID) -> None:
        """Garantit qu'il y a un élément par défaut s'il en existe au moins un."""
        has = await self.session.scalar(
            select(func.count()).select_from(model)
            .where(model.client_id == client_id, model.is_default.is_(True))
        )
        if not has:
            first = await self.session.scalar(
                select(model).where(model.client_id == client_id).order_by(model.created_at).limit(1)
            )
            if first is not None:
                first.is_default = True

    # --- véhicules --------------------------------------------------------------------

    async def vehicle_options(self) -> list[dict]:
        from app.models.vehicle_brand import VehicleBrand
        brands = await self.session.scalars(select(VehicleBrand).order_by(VehicleBrand.name))
        models = await self.session.scalars(select(VehicleModel).order_by(VehicleModel.name))
        by_brand: dict = {}
        for m in models:
            by_brand.setdefault(m.brand_id, []).append({"id": m.id, "name": m.name})
        return [
            {"id": b.id, "name": b.name, "models": by_brand.get(b.id, [])}
            for b in brands if b.name and by_brand.get(b.id)
        ]

    async def list_vehicles(self, user: User) -> list[dict]:
        cid = self._client_id(user)
        rows = await self.session.scalars(
            select(ClientVehicle).where(ClientVehicle.client_id == cid)
            .order_by(ClientVehicle.is_default.desc(), ClientVehicle.created_at)
            .execution_options(populate_existing=True)
        )
        return [serialize_vehicle(v) for v in rows]

    async def _vehicle(self, user: User, vid: UUID) -> ClientVehicle:
        v = await self.session.get(ClientVehicle, vid)
        if v is None or v.client_id != self._client_id(user):
            raise NotFoundError("Véhicule introuvable.")
        return v

    async def _resolve_model(self, data: dict) -> tuple[UUID | None, str | None, str | None]:
        """(modèle du référentiel, marque libre, modèle libre).
        Une saisie libre qui correspond à un modèle connu y est rattachée automatiquement."""
        from app.models.vehicle_brand import VehicleBrand
        if data.get("vehicle_model_id"):
            if await self.session.get(VehicleModel, data["vehicle_model_id"]) is None:
                raise NotFoundError("Modèle de véhicule introuvable.")
            return data["vehicle_model_id"], None, None
        brand, model = _clean(data.get("custom_brand")), _clean(data.get("custom_model"))
        if not brand or not model:
            raise BusinessRuleError("Indiquez la marque et le modèle du véhicule.")
        known = await self.session.scalar(
            select(VehicleModel.id).join(VehicleBrand, VehicleBrand.id == VehicleModel.brand_id)
            .where(func.lower(VehicleBrand.name) == brand.lower(),
                   func.lower(VehicleModel.name) == model.lower())
            .limit(1)
        )
        if known is not None:
            return known, None, None
        return None, brand, model

    async def save_vehicle(self, user: User, data: dict, vid: UUID | None = None) -> list[dict]:
        cid = self._client_id(user)
        model_id, custom_brand, custom_model = await self._resolve_model(data)
        if vid is None:
            n = await self.session.scalar(
                select(func.count()).select_from(ClientVehicle).where(ClientVehicle.client_id == cid))
            if n >= MAX_VEHICLES:
                raise BusinessRuleError(f"{MAX_VEHICLES} véhicules au maximum.")
            v = ClientVehicle(client_id=cid)
            self.session.add(v)
        else:
            v = await self._vehicle(user, vid)
        v.vehicle_model_id = model_id
        v.custom_brand, v.custom_model = custom_brand, custom_model
        v.year = data.get("year")
        for f in ("engine", "nickname", "plate"):
            setattr(v, f, _clean(data.get(f)))
        v.vin = (_clean(data.get("vin")) or "").upper() or None
        v.is_default = bool(data.get("is_default"))
        await self.session.flush()
        # Table VIN Kickas : chaque véhicule identifié apprend le code de son VIN.
        from app.services.vin import learn
        await learn(self.session, v.vin, model_id, v.year)
        if v.is_default:
            await self._unset_default(ClientVehicle, cid, v.id)
        await self._ensure_default(ClientVehicle, cid)
        await self.session.commit()
        return await self.list_vehicles(user)

    async def set_default_vehicle(self, user: User, vid: UUID) -> list[dict]:
        v = await self._vehicle(user, vid)
        await self._unset_default(ClientVehicle, v.client_id, v.id)
        v.is_default = True
        await self.session.commit()
        return await self.list_vehicles(user)

    async def delete_vehicle(self, user: User, vid: UUID) -> list[dict]:
        v = await self._vehicle(user, vid)
        cid = v.client_id
        keys = [k for p in v.photos for k in (p.storage_key, p.thumbnail_key)]
        await self.session.delete(v)
        await self.session.flush()
        await self._ensure_default(ClientVehicle, cid)
        await self.session.commit()
        await storage.delete_objects(keys)
        return await self.list_vehicles(user)

    # --- photos des véhicules ---------------------------------------------------------

    async def add_vehicle_photos(self, user: User, vid: UUID, files: list[UploadFile]) -> list[dict]:
        if not files:
            raise BusinessRuleError("Aucun fichier reçu.")
        v = await self._vehicle(user, vid)
        if len(v.photos) + len(files) > MAX_VEHICLE_PHOTOS:
            raise BusinessRuleError(f"{MAX_VEHICLE_PHOTOS} photos maximum par véhicule.")
        images = [await run_in_threadpool(process_image, await f.read()) for f in files]
        pos = max((p.position for p in v.photos), default=-1) + 1
        uploaded: list[str] = []
        try:
            for img in images:
                pid = uuid.uuid4()
                key = f"accounts/vehicles/{v.id}/{pid}.jpg"
                thumb = f"accounts/vehicles/{v.id}/{pid}_thumb.jpg"
                await storage.put_object(key, img.data, img.content_type)
                uploaded.append(key)
                await storage.put_object(thumb, img.thumbnail, img.content_type)
                uploaded.append(thumb)
                self.session.add(ClientVehiclePhoto(
                    id=pid, vehicle_id=v.id, storage_key=key, thumbnail_key=thumb, position=pos))
                pos += 1
            await self.session.commit()
        except BaseException:
            await self.session.rollback()
            await storage.delete_objects(uploaded)
            raise
        return await self.list_vehicles(user)

    async def delete_vehicle_photo(self, user: User, vid: UUID, photo_id: UUID) -> list[dict]:
        v = await self._vehicle(user, vid)
        photo = next((p for p in v.photos if p.id == photo_id), None)
        if photo is None:
            raise NotFoundError("Photo introuvable.")
        keys = [photo.storage_key, photo.thumbnail_key]
        await self.session.delete(photo)
        await self.session.commit()
        await storage.delete_objects(keys)
        return await self.list_vehicles(user)

    async def vehicle_photo_location(self, photo_id: UUID, *, thumbnail: bool) -> str:
        col = ClientVehiclePhoto.thumbnail_key if thumbnail else ClientVehiclePhoto.storage_key
        key = await self.session.scalar(select(col).where(ClientVehiclePhoto.id == photo_id))
        if key is None:
            raise NotFoundError("Photo introuvable.")
        return storage.public_url(key)

    # --- adresses ---------------------------------------------------------------------

    async def list_addresses(self, user: User) -> list[ClientAddress]:
        cid = self._client_id(user)
        return list(await self.session.scalars(
            select(ClientAddress).where(ClientAddress.client_id == cid)
            .order_by(ClientAddress.is_default.desc(), ClientAddress.created_at)
            .execution_options(populate_existing=True)
        ))

    async def get_address(self, user: User, aid: UUID) -> ClientAddress:
        a = await self.session.get(ClientAddress, aid)
        if a is None or a.client_id != self._client_id(user):
            raise NotFoundError("Adresse introuvable.")
        return a

    async def save_address(self, user: User, data: dict, aid: UUID | None = None) -> list[ClientAddress]:
        cid = self._client_id(user)
        if aid is None:
            n = await self.session.scalar(
                select(func.count()).select_from(ClientAddress).where(ClientAddress.client_id == cid))
            if n >= MAX_ADDRESSES:
                raise BusinessRuleError(f"{MAX_ADDRESSES} adresses au maximum.")
            a = ClientAddress(client_id=cid)
            self.session.add(a)
        else:
            a = await self.get_address(user, aid)
        for f in ("label", "recipient", "phone", "city", "area", "details"):
            setattr(a, f, _clean(data.get(f)))
        a.city = a.city or "Abidjan"
        a.is_default = bool(data.get("is_default"))
        await self.session.flush()
        if a.is_default:
            await self._unset_default(ClientAddress, cid, a.id)
        await self._ensure_default(ClientAddress, cid)
        await self.session.commit()
        return await self.list_addresses(user)

    async def set_default_address(self, user: User, aid: UUID) -> list[ClientAddress]:
        a = await self.get_address(user, aid)
        await self._unset_default(ClientAddress, a.client_id, a.id)
        a.is_default = True
        await self.session.commit()
        return await self.list_addresses(user)

    async def delete_address(self, user: User, aid: UUID) -> list[ClientAddress]:
        a = await self.get_address(user, aid)
        cid = a.client_id
        await self.session.delete(a)
        await self.session.flush()
        await self._ensure_default(ClientAddress, cid)
        await self.session.commit()
        return await self.list_addresses(user)

    async def default_address(self, client_id: UUID) -> ClientAddress | None:
        return await self.session.scalar(
            select(ClientAddress).where(ClientAddress.client_id == client_id)
            .order_by(ClientAddress.is_default.desc(), ClientAddress.created_at).limit(1)
        )
