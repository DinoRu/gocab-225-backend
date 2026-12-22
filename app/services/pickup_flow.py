"""Parcours spécifiques des commandes boutique.

- Remise au comptoir (retrait) : contrôle du code de retrait, encaissement des espèces si besoin,
  commande « retirée » (réception confirmée d'office) et invitation à donner un avis.
- Échéances automatiques (tâche de fond) :
    * Mobile Money non payé après ORDER_PAYMENT_TIMEOUT_HOURS → annulée, stock rendu ;
    * commande prête non retirée : rappel après PICKUP_REMINDER_DAYS, annulée (si non payée)
      après PICKUP_EXPIRY_DAYS, stock rendu. Une commande prête déjà payée n'est jamais annulée
      automatiquement (un remboursement serait nécessaire) : elle reste signalée au vendeur.
"""
import asyncio
import logging
from datetime import timedelta
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import BusinessRuleError
from app.models.shop import CatalogueOrder
from app.models.user import User
from app.services.payments import PaymentService, payable_amount
from app.services.shop import ShopService, serialize_order, utcnow
from app.services import pickup_qr

log = logging.getLogger(__name__)


def _fcfa(amount) -> str:
    return f"{int(amount):,}".replace(",", " ") + " FCFA"


class PickupFlowService:
    def __init__(self, session: AsyncSession):
        self.session = session
        self.shop = ShopService(session)
        self.payments = PaymentService(session)

    async def handover(self, admin: User, order_id: UUID, code: str, note: str | None = None) -> dict:
        order = await self.shop._load_order(order_id, lock=True)
        if order.fulfillment != "pickup":
            raise BusinessRuleError("Cette commande est livrée à domicile, pas retirée au comptoir.")
        if order.status != "ready":
            raise BusinessRuleError("La commande doit d'abord être « prête au retrait ».")
        # Code tapé, ou QR code scanné (« KICKAS-RETRAIT:<commande>:<code> »).
        number, given = pickup_qr.parse(code)
        if number is not None and number != order.order_number:
            raise BusinessRuleError(f"Ce QR code est celui de la commande {number}, pas de {order.order_number}.")
        if not order.pickup_code or given != order.pickup_code:
            raise BusinessRuleError("Code de retrait incorrect : vérifiez-le avec le client.")

        cash = None
        if order.payment_status != "paid":
            await self.payments._refresh_pending(order)
        if order.payment_status != "paid":
            if order.payment_status == "pending":
                raise BusinessRuleError(
                    "Un paiement Mobile Money est en cours : attendez son résultat avant de remettre la commande."
                )
            if order.pickup_point and not order.pickup_point.accepts_cash:
                raise BusinessRuleError(
                    f"Le point « {order.pickup_point.name} » n'accepte pas les espèces : "
                    "la commande doit être payée par Mobile Money avant la remise."
                )
            cash = payable_amount(order)
            # Encaissement espèces : même écriture que l'encaissement manuel.
            from app.models.shop import OrderPayment
            import uuid
            pay = OrderPayment(
                provider="cash", transaction_id=f"CASH{uuid.uuid4().hex[:16].upper()}", amount=cash,
                status="pending", recorded_by=admin.id, operator="ESPECES",
                message=((note or "").strip() or "Encaissé à la remise au comptoir")[:300],
            )
            order.payments.append(pay)
            order.payment_method = "cash"
            await self.payments._apply(order, pay, "accepted", amount=cash)

        order.status = "delivered"
        order.delivered_at = func.now()
        order.received_by_client = True
        order.client_received_at = func.now()
        order.payment_due_at = None
        lines = [f"Commande {order.order_number} retirée au point « {order.pickup_point.name if order.pickup_point else 'de retrait'} »."]
        if cash is not None:
            lines.append(f"Paiement en espèces reçu : {_fcfa(cash)}. Votre facture est disponible dans votre commande.")
        lines.append("Merci pour votre confiance ! Donnez-nous votre avis sur le retrait et sur les pièces depuis votre commande.")
        await self.shop._post_in_order_thread(order, "\n".join(lines), role="admin")
        await self.session.commit()
        return serialize_order(await self.shop._load_order(order_id), admin=True)

    # --- échéances automatiques -------------------------------------------------

    async def _cancel(self, order: CatalogueOrder, reason: str) -> None:
        for p in order.payments:
            if p.status == "pending":
                p.status = "cancelled"
        order.status = "cancelled"
        order.payment_due_at = None
        await self.shop._restore_stock(order)
        await self.shop._post_in_order_thread(order, reason, role="admin")

    async def sweep(self) -> dict:
        """Applique les échéances. Renvoie le nombre de commandes traitées par règle."""
        now = utcnow()
        done = {"unpaid_cancelled": 0, "pickup_reminded": 0, "pickup_expired": 0}

        # 1. Mobile Money non payé à l'échéance (avant expédition / mise à disposition).
        ids = list(await self.session.scalars(
            select(CatalogueOrder.id).where(
                CatalogueOrder.status.in_(("pending", "confirmed")),
                CatalogueOrder.payment_method == "mobile_money",
                CatalogueOrder.payment_status != "paid",
                CatalogueOrder.payment_due_at.is_not(None), CatalogueOrder.payment_due_at < now,
            )
        ))
        for oid in ids:
            order = await self.shop._load_order(oid, lock=True)
            if order.payment_status == "pending":
                await self.payments._refresh_pending(order)
            if order.status not in ("pending", "confirmed") or order.payment_status in ("paid", "pending"):
                await self.session.commit()   # paiement en cours ou reçu entre-temps : on attend
                continue
            await self._cancel(order, (
                f"Commande {order.order_number} annulée automatiquement : paiement non reçu sous "
                f"{settings.ORDER_PAYMENT_TIMEOUT_HOURS} h. Les pièces ont été remises en vente ; "
                "vous pouvez repasser commande à tout moment."
            ))
            await self.session.commit()
            done["unpaid_cancelled"] += 1

        # 2. Rappel de retrait (sauf commande non payée déjà échue : elle est annulée juste après).
        remind_before = now - timedelta(days=settings.PICKUP_REMINDER_DAYS)
        expire_before = now - timedelta(days=settings.PICKUP_EXPIRY_DAYS)
        ids = list(await self.session.scalars(
            select(CatalogueOrder.id).where(
                CatalogueOrder.status == "ready", CatalogueOrder.pickup_reminded_at.is_(None),
                CatalogueOrder.ready_at < remind_before,
                (CatalogueOrder.payment_status == "paid") | (CatalogueOrder.ready_at >= expire_before),
            )
        ))
        for oid in ids:
            order = await self.shop._load_order(oid, lock=True)
            if order.status != "ready" or order.pickup_reminded_at is not None:
                await self.session.commit()
                continue
            lines = [
                f"Rappel : votre commande {order.order_number} vous attend au point de retrait.",
                f"Code de retrait : {order.pickup_code}",
                *self.shop.pickup_point_lines(order),
            ]
            if order.payment_status != "paid":
                deadline = order.ready_at + timedelta(days=settings.PICKUP_EXPIRY_DAYS)
                lines.append(
                    f"À régler en espèces : {_fcfa(payable_amount(order))}. "
                    f"Sans retrait avant le {deadline:%d/%m/%Y}, la commande sera annulée."
                )
            await self.shop._post_in_order_thread(order, "\n".join(lines), role="admin")
            order.pickup_reminded_at = now
            await self.session.commit()
            done["pickup_reminded"] += 1

        # 3. Retrait non effectué (commande non payée) : annulée.
        ids = list(await self.session.scalars(
            select(CatalogueOrder.id).where(
                CatalogueOrder.status == "ready", CatalogueOrder.payment_status != "paid",
                CatalogueOrder.ready_at < expire_before,
            )
        ))
        for oid in ids:
            order = await self.shop._load_order(oid, lock=True)
            if order.payment_status == "pending":
                await self.payments._refresh_pending(order)
            if order.status != "ready" or order.payment_status in ("paid", "pending"):
                await self.session.commit()
                continue
            await self._cancel(order, (
                f"Commande {order.order_number} annulée : elle n'a pas été retirée sous "
                f"{settings.PICKUP_EXPIRY_DAYS} jours. Les pièces ont été remises en vente."
            ))
            await self.session.commit()
            done["pickup_expired"] += 1
        return done


async def sweep_once() -> dict | None:
    """Une passe, protégée par un verrou Postgres (une seule instance à la fois)."""
    from app.database.session import async_session_factory
    async with async_session_factory() as session:
        got = await session.scalar(text("SELECT pg_try_advisory_lock(hashtext('order_sweeper'))"))
        if not got:
            return None
        try:
            return await PickupFlowService(session).sweep()
        finally:
            await session.rollback()
            await session.execute(text("SELECT pg_advisory_unlock(hashtext('order_sweeper'))"))
            await session.commit()


async def sweeper_loop() -> None:
    await asyncio.sleep(15)  # laisse l'API démarrer
    while True:
        try:
            res = await sweep_once()
            if res and any(res.values()):
                log.info("Échéances des commandes : %s", res)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — la boucle ne doit jamais s'arrêter
            log.exception("Échéances des commandes : erreur")
        await asyncio.sleep(max(60, settings.ORDER_SWEEP_INTERVAL_SECONDS))
