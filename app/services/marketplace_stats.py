"""Tableau de bord du marketplace (boutique en ligne) : ventes, encaissements, commandes à traiter."""
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import Date, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.catalogue import CatalogueItem
from app.models.pickup_point import PickupPoint
from app.models.sales import SalesClient
from app.models.shop import CatalogueOrder, CatalogueOrderItem, OrderPayment, OrderReturn
from app.models.user import User
from app.services.messaging import MessagingService
from app.services.shop import _order_totals

LOW_STOCK = 3          # seuil d'alerte de stock pour les pièces en ligne
ZERO = Decimal("0")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _pct(cur: Decimal | int, prev: Decimal | int) -> float | None:
    """Évolution en % par rapport à la période précédente (None si pas de base)."""
    if not prev:
        return None
    return round((float(cur) - float(prev)) / float(prev) * 100, 1)


class MarketplaceStats:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def _orders_between(self, start: datetime, end: datetime) -> list[CatalogueOrder]:
        return list(await self.session.scalars(
            select(CatalogueOrder).where(
                CatalogueOrder.created_at >= start, CatalogueOrder.created_at < end,
                CatalogueOrder.status != "offered",
            )
        ))

    async def _collected(self, start: datetime, end: datetime) -> Decimal:
        return await self.session.scalar(
            select(func.coalesce(func.sum(OrderPayment.amount), 0)).where(
                OrderPayment.status == "accepted",
                OrderPayment.updated_at >= start, OrderPayment.updated_at < end,
            )
        ) or ZERO

    async def dashboard(self, days: int = 30) -> dict:
        now = _utcnow()
        start = now - timedelta(days=days)
        prev_start = start - timedelta(days=days)

        orders = await self._orders_between(start, now)
        prev_orders = await self._orders_between(prev_start, start)

        def summarize(lst: list[CatalogueOrder]) -> dict:
            valid = [o for o in lst if o.status != "cancelled"]
            sales = sum((_order_totals(o)[0] for o in valid), ZERO)
            return {
                "orders": len(valid), "cancelled": len(lst) - len(valid), "sales": sales,
                "avg": (sales / len(valid)).quantize(Decimal("1")) if valid else ZERO,
            }

        cur, prev = summarize(orders), summarize(prev_orders)
        collected = await self._collected(start, now)
        prev_collected = await self._collected(prev_start, start)

        new_clients = await self.session.scalar(
            select(func.count()).select_from(User).where(User.role == "client", User.created_at >= start)
        ) or 0
        prev_new_clients = await self.session.scalar(
            select(func.count()).select_from(User).where(
                User.role == "client", User.created_at >= prev_start, User.created_at < start,
            )
        ) or 0
        buyers = len({o.client_id for o in orders if o.status != "cancelled"})

        # --- séries journalières : commandes (TTC) et encaissements -----------------
        by_day: dict[date, dict] = {
            (start + timedelta(days=i + 1)).date(): {"orders": 0, "sales": ZERO, "collected": ZERO}
            for i in range(days)
        }
        for o in orders:
            if o.status == "cancelled":
                continue
            d = by_day.setdefault(o.created_at.date(), {"orders": 0, "sales": ZERO, "collected": ZERO})
            d["orders"] += 1
            d["sales"] += _order_totals(o)[0]
        for day, amount in (await self.session.execute(
            select(cast(OrderPayment.updated_at, Date), func.sum(OrderPayment.amount))
            .where(OrderPayment.status == "accepted", OrderPayment.updated_at >= start)
            .group_by(cast(OrderPayment.updated_at, Date))
        )).all():
            by_day.setdefault(day, {"orders": 0, "sales": ZERO, "collected": ZERO})["collected"] += amount
        series = [{"date": d, **v} for d, v in sorted(by_day.items())]

        # --- encaissements par mode ----------------------------------------------------
        by_method = defaultdict(lambda: {"count": 0, "amount": ZERO})
        for provider, operator, n, amount in (await self.session.execute(
            select(OrderPayment.provider, OrderPayment.operator, func.count(), func.sum(OrderPayment.amount))
            .where(OrderPayment.status == "accepted", OrderPayment.updated_at >= start)
            .group_by(OrderPayment.provider, OrderPayment.operator)
        )).all():
            key = "Espèces" if provider == "cash" else f"Mobile Money{' · ' + operator if operator and provider != 'simulation' else ''}"
            by_method[key]["count"] += n
            by_method[key]["amount"] += amount
        payments_by_method = [{"label": k, **v} for k, v in sorted(by_method.items(), key=lambda x: -x[1]["amount"])]

        # --- répartition des commandes de la période ---------------------------------
        status_counts = defaultdict(int)
        fulfillment = {"delivery": 0, "pickup": 0}
        for o in orders:
            status_counts[o.status] += 1
            if o.status != "cancelled":
                fulfillment[o.fulfillment] = fulfillment.get(o.fulfillment, 0) + 1

        # --- top pièces / clients / points de retrait ------------------------------
        valid_ids = [o.id for o in orders if o.status != "cancelled"]
        top_products = []
        if valid_ids:
            rows = (await self.session.execute(
                select(
                    CatalogueOrderItem.item_id, CatalogueOrderItem.reference, CatalogueOrderItem.designation,
                    func.sum(CatalogueOrderItem.quantity),
                    func.sum(CatalogueOrderItem.quantity * CatalogueOrderItem.unit_price),
                )
                .where(CatalogueOrderItem.order_id.in_(valid_ids))
                .group_by(CatalogueOrderItem.item_id, CatalogueOrderItem.reference, CatalogueOrderItem.designation)
                .order_by(func.sum(CatalogueOrderItem.quantity * CatalogueOrderItem.unit_price).desc())
                .limit(8)
            )).all()
            top_products = [
                {"item_id": r[0], "reference": r[1], "designation": r[2], "quantity": int(r[3]), "sales_ht": r[4]}
                for r in rows
            ]
        per_client: dict = defaultdict(lambda: {"orders": 0, "sales": ZERO})
        for o in orders:
            if o.status != "cancelled":
                per_client[o.client_id]["orders"] += 1
                per_client[o.client_id]["sales"] += _order_totals(o)[0]
        names = {
            c.id: c.name for c in await self.session.scalars(
                select(SalesClient).where(SalesClient.id.in_(list(per_client)))
            )
        } if per_client else {}
        top_clients = sorted(
            ({"client_id": cid, "name": names.get(cid, "—"), **v} for cid, v in per_client.items()),
            key=lambda x: -x["sales"],
        )[:8]
        pickup_usage = []
        pp_counts = defaultdict(int)
        for o in orders:
            if o.status != "cancelled" and o.pickup_point_id:
                pp_counts[o.pickup_point_id] += 1
        if pp_counts:
            pts = {p.id: p.name for p in await self.session.scalars(
                select(PickupPoint).where(PickupPoint.id.in_(list(pp_counts))))}
            pickup_usage = sorted(
                ({"id": k, "name": pts.get(k, "—"), "orders": n} for k, n in pp_counts.items()),
                key=lambda x: -x["orders"],
            )

        # --- à traiter maintenant (indépendant de la période) -------------------------
        live = (await self.session.execute(
            select(CatalogueOrder.status, func.count()).group_by(CatalogueOrder.status)
        )).all()
        live_status = {s: n for s, n in live}
        open_orders = list(await self.session.scalars(
            select(CatalogueOrder).where(
                CatalogueOrder.status.in_(("pending", "confirmed", "shipped", "ready", "delivered")),
                CatalogueOrder.payment_status != "paid",
            )
        ))
        to_collect = sum((_order_totals(o)[0] for o in open_orders), ZERO)
        cash_at_pickup = sum(
            (_order_totals(o)[0] for o in open_orders if o.payment_method == "cash"), ZERO
        )
        # Par parcours : livraison (payée → à expédier) / retrait (à préparer, puis à remettre).
        flow: dict = defaultdict(int)
        for st, ff, pay, method, n in (await self.session.execute(
            select(CatalogueOrder.status, CatalogueOrder.fulfillment, CatalogueOrder.payment_status,
                   CatalogueOrder.payment_method, func.count())
            .where(CatalogueOrder.status.in_(("confirmed", "ready")))
            .group_by(CatalogueOrder.status, CatalogueOrder.fulfillment, CatalogueOrder.payment_status,
                      CatalogueOrder.payment_method)
        )).all():
            # Espèces à la livraison : expédiable sans attendre, le livreur encaisse.
            flow[(st, ff, pay == "paid" or (ff == "delivery" and method == "cash"))] += n
        to_ship = flow.get(("confirmed", "delivery", True), 0)
        awaiting_payment = flow.get(("confirmed", "delivery", False), 0)
        to_prepare = flow.get(("confirmed", "pickup", True), 0) + flow.get(("confirmed", "pickup", False), 0)
        awaiting_pickup = flow.get(("ready", "pickup", True), 0) + flow.get(("ready", "pickup", False), 0)
        late_pickups = await self.session.scalar(
            select(func.count()).select_from(CatalogueOrder).where(
                CatalogueOrder.status == "ready",
                CatalogueOrder.ready_at < func.now() - timedelta(days=settings.PICKUP_REMINDER_DAYS),
            )
        ) or 0
        cash_ready = sum(
            (_order_totals(o)[0] for o in open_orders if o.payment_method == "cash" and o.status == "ready"), ZERO
        )
        mm_pending = await self.session.scalar(
            select(func.count()).select_from(CatalogueOrder).where(CatalogueOrder.payment_status == "pending")
        ) or 0
        # Confirmées mais pas encore payées : risque (pièces réservées sans règlement).
        unpaid_confirmed = sum(1 for o in open_orders if o.status in ("confirmed", "shipped") and o.payment_method != "cash")
        low_stock = list(await self.session.scalars(
            select(CatalogueItem).where(
                CatalogueItem.is_published.is_(True), CatalogueItem.stock_quantity <= LOW_STOCK,
            ).order_by(CatalogueItem.stock_quantity, CatalogueItem.designation).limit(10)
        ))
        low_stock_total = await self.session.scalar(
            select(func.count()).select_from(CatalogueItem).where(
                CatalogueItem.is_published.is_(True), CatalogueItem.stock_quantity <= LOW_STOCK,
            )
        ) or 0
        unread = await MessagingService(self.session).unread_total("admin")

        recent = list(await self.session.scalars(
            select(CatalogueOrder).where(CatalogueOrder.status != "offered")
            .order_by(CatalogueOrder.created_at.desc()).limit(8)
        ))

        return {
            "days": days,
            "kpis": {
                "sales": cur["sales"], "sales_change": _pct(cur["sales"], prev["sales"]),
                "collected": collected, "collected_change": _pct(collected, prev_collected),
                "orders": cur["orders"], "orders_change": _pct(cur["orders"], prev["orders"]),
                "average_order": cur["avg"], "average_order_change": _pct(cur["avg"], prev["avg"]),
                "cancelled": cur["cancelled"],
                "buyers": buyers,
                "new_clients": new_clients, "new_clients_change": _pct(new_clients, prev_new_clients),
            },
            "todo": {
                "to_confirm": live_status.get("pending", 0),
                "to_ship": to_ship,
                "awaiting_payment": awaiting_payment,
                "to_prepare": to_prepare,
                "awaiting_pickup": awaiting_pickup,
                "late_pickups": late_pickups,
                "cash_ready": cash_ready,
                "returns_open": await self.session.scalar(
                    select(func.count()).select_from(OrderReturn).where(OrderReturn.status.in_(("requested", "received")))
                ) or 0,
                "pro_requests": await self.session.scalar(
                    select(func.count()).select_from(SalesClient).where(SalesClient.pro_status == "pending")
                ) or 0,
                "in_transit": live_status.get("shipped", 0),
                "offers_waiting": live_status.get("offered", 0),
                "payments_pending": mm_pending,
                "unpaid_confirmed": unpaid_confirmed,
                "to_collect": to_collect,
                "cash_at_pickup": cash_at_pickup,
                "unread_messages": unread,
                "low_stock": low_stock_total,
            },
            "series": series,
            "status_breakdown": [{"status": s, "count": n} for s, n in sorted(status_counts.items())],
            "fulfillment": fulfillment,
            "payments_by_method": payments_by_method,
            "top_products": top_products,
            "top_clients": top_clients,
            "pickup_usage": pickup_usage,
            "low_stock_items": [
                {"id": i.id, "reference": i.reference, "designation": i.designation, "stock": i.stock_quantity}
                for i in low_stock
            ],
            "recent_orders": [
                {
                    "id": o.id, "order_number": o.order_number, "client": o.client.name, "status": o.status,
                    "payment_status": o.payment_status, "total_ttc": _order_totals(o)[0],
                    "created_at": o.created_at, "fulfillment": o.fulfillment,
                }
                for o in recent
            ],
        }
