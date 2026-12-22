"""Points de retrait : gestion (admin), liste publique, choix au moment de la commande."""
from decimal import Decimal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BusinessRuleError, NotFoundError
from app.models.pickup_point import PickupPoint
from app.models.shop import CatalogueOrder

FIELDS = ("name", "city", "area", "address", "phone", "opening_hours", "latitude", "longitude",
          "accepts_cash", "is_active")


def serialize_pickup_point(p: PickupPoint | None) -> dict | None:
    if p is None:
        return None
    return {
        "id": p.id, "name": p.name, "city": p.city, "area": p.area, "address": p.address,
        "phone": p.phone, "opening_hours": p.opening_hours,
        "latitude": float(p.latitude), "longitude": float(p.longitude),
        "accepts_cash": p.accepts_cash, "is_active": p.is_active,
    }


def check_fulfillment(fulfillment: str, point: PickupPoint | None, payment_method: str) -> None:
    """Règles : livraison → Mobile Money ou espèces au livreur ; retrait → Mobile Money ou espèces
    (si le point les accepte)."""
    if fulfillment == "pickup":
        if point is None or not point.is_active:
            raise BusinessRuleError("Choisissez un point de retrait ouvert.")
        if payment_method == "cash" and not point.accepts_cash:
            raise BusinessRuleError(f"Le point « {point.name} » n'accepte pas le paiement en espèces.")


class PickupPointService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def list(self, *, active_only: bool = True) -> list[dict]:
        stmt = select(PickupPoint).order_by(PickupPoint.city, PickupPoint.name)
        if active_only:
            stmt = stmt.where(PickupPoint.is_active.is_(True))
        points = list(await self.session.scalars(stmt))
        if active_only:
            return [serialize_pickup_point(p) for p in points]
        counts = dict((await self.session.execute(
            select(CatalogueOrder.pickup_point_id, func.count())
            .where(CatalogueOrder.pickup_point_id.is_not(None))
            .group_by(CatalogueOrder.pickup_point_id)
        )).all())
        return [{**serialize_pickup_point(p), "order_count": counts.get(p.id, 0)} for p in points]

    async def get(self, point_id: UUID) -> PickupPoint:
        p = await self.session.get(PickupPoint, point_id)
        if p is None:
            raise NotFoundError("Point de retrait introuvable.")
        return p

    async def save(self, data: dict, point_id: UUID | None = None) -> dict:
        p = await self.get(point_id) if point_id else PickupPoint()
        for f in FIELDS:
            if f in data:
                v = data[f]
                if isinstance(v, str):
                    v = v.strip() or None
                setattr(p, f, v)
        if not p.name:
            raise BusinessRuleError("Le nom du point de retrait est obligatoire.")
        p.city = p.city or "Abidjan"
        if not (Decimal(-90) <= Decimal(p.latitude) <= Decimal(90) and Decimal(-180) <= Decimal(p.longitude) <= Decimal(180)):
            raise BusinessRuleError("Coordonnées GPS invalides.")
        if point_id is None:
            self.session.add(p)
        await self.session.commit()
        await self.session.refresh(p)
        return serialize_pickup_point(p)

    async def delete(self, point_id: UUID) -> None:
        """Supprime un point jamais utilisé ; sinon il est seulement désactivé (historique des commandes)."""
        p = await self.get(point_id)
        used = await self.session.scalar(
            select(func.count()).select_from(CatalogueOrder).where(CatalogueOrder.pickup_point_id == p.id)
        )
        if used:
            p.is_active = False
        else:
            await self.session.delete(p)
        await self.session.commit()
