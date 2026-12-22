"""Paiement des commandes boutique : Mobile Money (agrégateur) ou espèces (au point de retrait ou au livreur)."""
import uuid
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import BusinessRuleError, NotFoundError
from app.models.shop import CatalogueOrder, OrderPayment
from app.models.user import User
from app.services.payment_providers import get_provider
from app.services.shop import ShopService, _order_totals, serialize_order

PAYABLE_STATUSES = ("pending", "confirmed", "shipped", "ready", "delivered")

# Code opérateur enregistré sur le paiement (même forme que ce que renvoie l'agrégateur).
OPERATOR_CODES = {"wave": "WAVECI", "orange": "OMCIV2"}   # moyens acceptés : Wave, Orange Money


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)  # UTC naïf, comme now() SQL


def payable_amount(order: CatalogueOrder) -> Decimal:
    """Montant à payer en FCFA entiers, multiple de 5 (contrainte des opérateurs Mobile Money)."""
    total, _ = _order_totals(order)
    a = int(total.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return Decimal(a - a % 5)


class PaymentService:
    def __init__(self, session: AsyncSession):
        self.session = session
        self.shop = ShopService(session)

    async def _client_order(self, user: User, order_id: UUID) -> CatalogueOrder:
        order = await self.shop._load_order(order_id, lock=True)
        if user.client_id is None or order.client_id != user.client_id:
            raise NotFoundError("Commande introuvable.")
        return order

    async def _apply(self, order: CatalogueOrder, pay: OrderPayment, status: str, *,
                     amount: Decimal | None = None, **info) -> None:
        """Met à jour une tentative et, si elle est acceptée pour le bon montant, la commande."""
        for k, v in info.items():
            if v is not None:
                setattr(pay, k, v)
        if pay.status == "accepted":
            return  # définitif
        pay.status = status
        if status == "accepted":
            if amount is not None and amount < pay.amount:
                pay.message = f"Montant reçu ({amount}) inférieur au montant attendu ({pay.amount}) : à vérifier."
                return
            order.payment_status = "paid"
            order.paid_at = _now()
            order.paid_amount = amount if amount is not None else pay.amount
        elif order.payment_status == "pending" and not any(
            p.status == "pending" and p.id != pay.id for p in order.payments
        ):
            order.payment_status = "unpaid"

    async def _refresh_pending(self, order: CatalogueOrder) -> None:
        """Relit auprès de l'agrégateur les tentatives en cours (jamais de confiance au navigateur)."""
        for pay in [p for p in order.payments if p.status == "pending" and p.provider == "cinetpay"]:
            res = await get_provider("cinetpay").check(pay.transaction_id)
            await self._apply(
                order, pay, res.status, amount=res.amount, operator=res.operator,
                operator_reference=res.operator_reference, message=res.message, raw=res.raw,
            )

    # --- client ---------------------------------------------------------------

    async def start_mobile_money(
        self, user: User, order_id: UUID, *, operator: str | None = None, app: bool = False,
    ) -> dict:
        order = await self._client_order(user, order_id)
        if order.status not in PAYABLE_STATUSES:
            raise BusinessRuleError("Cette commande ne peut pas être payée.")
        await self._refresh_pending(order)
        if order.payment_status == "paid":
            await self.session.commit()
            raise BusinessRuleError("Cette commande est déjà payée.")
        provider = get_provider()
        amount = payable_amount(order)
        if amount <= 0:
            raise BusinessRuleError("Montant à payer invalide.")
        tx = f"GC{uuid.uuid4().hex[:18].upper()}"
        api = settings.PUBLIC_API_URL.rstrip("/") + settings.API_V1_PREFIX
        init = await provider.init(
            transaction_id=tx, amount=amount,
            description=f"Commande {order.order_number} Kickas",
            notify_url=f"{api}/payments/cinetpay/notify",
            return_url=f"{api}/payments/return/{order.id}" + ("?app=1" if app else ""),
            customer={
                "customer_name": order.client.name,
                "customer_phone_number": order.delivery_phone,
            },
            operator=operator or order.payment_operator,
        )
        # Les anciennes tentatives restées en attente sont abandonnées au profit de la nouvelle.
        for p in order.payments:
            if p.status == "pending":
                p.status = "cancelled"
        order.payments.append(OrderPayment(
            provider=provider.name, transaction_id=tx, amount=amount, status="pending",
            payment_url=init.payment_url, raw=init.raw,
        ))
        order.payment_method = "mobile_money"
        if operator:
            order.payment_operator = operator
        order.payment_status = "pending"
        await self.session.commit()
        return {"payment_url": init.payment_url, "transaction_id": tx, "amount": amount}

    async def refresh(self, order_id: UUID, *, user: User | None = None, admin: bool = False) -> dict:
        order = await (self._client_order(user, order_id) if user else self.shop._load_order(order_id, lock=True))
        await self._refresh_pending(order)
        await self.session.commit()
        return serialize_order(await self.shop._load_order(order_id), admin=admin)

    async def simulate(self, user: User, transaction_id: str, outcome: str) -> dict:
        if not settings.DEBUG:
            raise NotFoundError("Paiement introuvable.")
        pay = await self.session.scalar(
            select(OrderPayment).where(OrderPayment.transaction_id == transaction_id).with_for_update()
        )
        if pay is None or pay.provider != "simulation":
            raise NotFoundError("Paiement introuvable.")
        order = await self._client_order(user, pay.order_id)
        if pay.status != "pending":
            raise BusinessRuleError("Ce paiement a déjà été traité.")
        status = {"success": "accepted", "failure": "refused", "cancel": "cancelled"}[outcome]
        await self._apply(order, pay, status, amount=pay.amount,
                          operator=OPERATOR_CODES.get(order.payment_operator or "", "SIMULATION"),
                          message="Paiement simulé (développement).")
        await self.session.commit()
        return serialize_order(await self.shop._load_order(order.id))

    async def simulation_info(self, user: User, transaction_id: str) -> dict:
        if not settings.DEBUG:
            raise NotFoundError("Paiement introuvable.")
        pay = await self.session.scalar(select(OrderPayment).where(OrderPayment.transaction_id == transaction_id))
        if pay is None or pay.provider != "simulation":
            raise NotFoundError("Paiement introuvable.")
        order = await self._client_order(user, pay.order_id)
        return {"transaction_id": pay.transaction_id, "amount": pay.amount, "status": pay.status,
                "order_id": order.id, "order_number": order.order_number,
                "operator": order.payment_operator}

    # --- agrégateur (notification serveur à serveur) ---------------------------

    async def notify(self, transaction_id: str) -> None:
        pay = await self.session.scalar(select(OrderPayment).where(OrderPayment.transaction_id == transaction_id))
        if pay is None:
            return
        order = await self.shop._load_order(pay.order_id, lock=True)
        await self._refresh_pending(order)
        await self.session.commit()

    # --- vendeur ----------------------------------------------------------------

    async def record_cash(self, admin: User, order_id: UUID, note: str | None = None) -> dict:
        """Encaissement en espèces (au point de retrait ou par le livreur) : la commande passe « payée »."""
        order = await self.shop._load_order(order_id, lock=True)
        if order.status not in PAYABLE_STATUSES:
            raise BusinessRuleError("Cette commande ne peut pas être encaissée.")
        await self._refresh_pending(order)
        if order.payment_status == "paid":
            await self.session.commit()
            raise BusinessRuleError("Cette commande est déjà payée.")
        for p in order.payments:
            if p.status == "pending":
                p.status = "cancelled"
        amount = payable_amount(order)
        pay = OrderPayment(
            provider="cash", transaction_id=f"CASH{uuid.uuid4().hex[:16].upper()}", amount=amount,
            status="pending", recorded_by=admin.id, operator="ESPECES",
            message=(note or "").strip()[:300] or None,
        )
        order.payments.append(pay)
        order.payment_method = "cash"
        await self._apply(order, pay, "accepted", amount=amount)
        await self.session.commit()
        return serialize_order(await self.shop._load_order(order_id), admin=True)
