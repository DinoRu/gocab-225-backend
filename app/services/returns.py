"""Retours et garantie de compatibilité.

- Le client peut demander un retour sur une commande livrée / retirée, dans les
  RETURN_WINDOW_DAYS jours ; pour une pièce défectueuse, jusqu'à la fin de sa garantie.
- Garantie de compatibilité : une pièce annoncée compatible avec un véhicule (fiche avec
  compatibilités) qui ne lui correspond pas est reprise et remboursée intégralement.
  Il en va de même pour une erreur du vendeur (mauvaise pièce, pièce abîmée, défectueuse sous garantie).
- Cycle : demandé → accepté → reçu (remise en stock facultative) → résolu (remboursement / échange) ; ou refusé.
"""
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Integer, cast, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import BusinessRuleError, NotFoundError
from app.models.catalogue import CatalogueFitment, CatalogueItem
from app.models.shop import CatalogueOrder, OrderReturn, OrderReturnLine
from app.models.user import User
from app.services.conversations import post_message
from app.services.shop import _with_vat, utcnow

REASON_LABELS = {
    "incompatible": "Pièce incompatible avec mon véhicule",
    "defective": "Pièce défectueuse",
    "wrong_item": "Pièce différente de celle commandée",
    "damaged": "Pièce abîmée à la réception",
    "other": "Autre raison (changement d'avis…)",
}
STATUS_LABELS = {
    "requested": "Demande envoyée", "approved": "Retour accepté", "rejected": "Retour refusé",
    "received": "Pièce reçue", "resolved": "Clôturé",
}
OPEN = ("requested", "approved", "received")


def _date(d: datetime | None) -> str:
    return d.strftime("%d/%m/%Y") if d else "—"


def serialize_return(r: OrderReturn, *, admin: bool = False) -> dict:
    lines, value_ht = [], Decimal("0")
    for ln in r.lines:
        it = ln.order_item
        value_ht += Decimal(it.unit_price) * ln.quantity
        lines.append({
            "order_item_id": it.id, "item_id": it.item_id, "reference": it.reference,
            "designation": it.designation, "quantity": ln.quantity, "unit_price": it.unit_price,
            "condition": it.condition,
        })
    data = {
        "id": r.id, "return_number": r.return_number, "order_id": r.order_id,
        "order_number": r.order.order_number if r.order else None,
        "reason": r.reason, "reason_label": REASON_LABELS.get(r.reason, r.reason),
        "vehicle": r.vehicle, "description": r.description,
        "status": r.status, "status_label": STATUS_LABELS.get(r.status, r.status),
        "guarantee": r.guarantee, "resolution": r.resolution, "refund_amount": r.refund_amount,
        "restocked": r.restocked, "admin_note": r.admin_note,
        "value_ttc": _with_vat(value_ht, r.order.vat_applicable) if r.order else value_ht,
        "lines": lines, "created_at": r.created_at, "decided_at": r.decided_at,
        "received_at": r.received_at, "resolved_at": r.resolved_at,
    }
    if admin:
        data["client"] = {"id": r.client.id, "name": r.client.name, "phone": r.client.phone}
    return data


class ReturnService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # --- éligibilité ----------------------------------------------------------------

    async def _returned_qty(self, order_id: UUID) -> dict[UUID, int]:
        rows = await self.session.execute(
            select(OrderReturnLine.order_item_id, func.sum(OrderReturnLine.quantity))
            .join(OrderReturn, OrderReturn.id == OrderReturnLine.return_id)
            .where(OrderReturn.order_id == order_id, OrderReturn.status != "rejected")
            .group_by(OrderReturnLine.order_item_id)
        )
        return {k: int(v) for k, v in rows.all()}

    async def _fitted(self, item_ids: list[UUID]) -> set[UUID]:
        if not item_ids:
            return set()
        return set(await self.session.scalars(
            select(CatalogueFitment.item_id).where(CatalogueFitment.item_id.in_(item_ids)).distinct()
        ))

    async def eligibility(self, order: CatalogueOrder) -> dict:
        """Ce que le client peut encore retourner, et jusqu'à quand."""
        if order.status != "delivered" or order.delivered_at is None:
            return {"can_return": False, "reason": "Le retour est possible après la livraison ou le retrait.",
                    "deadline": None, "lines": []}
        now = utcnow()
        base = order.delivered_at + timedelta(days=settings.RETURN_WINDOW_DAYS)
        returned = await self._returned_qty(order.id)
        fitted = await self._fitted([it.item_id for it in order.items if it.item_id])
        lines, open_any = [], False
        for it in order.items:
            left = it.quantity - returned.get(it.id, 0)
            warranty_end = order.delivered_at + timedelta(days=it.warranty_days) if it.warranty_days else None
            line_open = left > 0 and (now <= base or (warranty_end is not None and now <= warranty_end))
            open_any = open_any or line_open
            lines.append({
                "order_item_id": it.id, "reference": it.reference, "designation": it.designation,
                "quantity": it.quantity, "returnable_qty": max(left, 0),
                "compatibility_guarantee": it.item_id in fitted,
                "warranty_days": it.warranty_days,
                "warranty_until": warranty_end, "condition": it.condition,
            })
        return {
            "can_return": open_any,
            "reason": None if open_any else "Le délai de retour est dépassé ou toutes les pièces ont déjà été retournées.",
            "deadline": base, "window_days": settings.RETURN_WINDOW_DAYS, "lines": lines,
        }

    async def _order_for(self, user: User, order_id: UUID) -> CatalogueOrder:
        order = await self.session.get(CatalogueOrder, order_id)
        if order is None or order.client_id != user.client_id:
            raise NotFoundError("Commande introuvable.")
        return order

    async def _next_number(self) -> str:
        await self.session.execute(text("SELECT pg_advisory_xact_lock(hashtext('order_returns_number'))"))
        prefix = f"RET-{utcnow().year}-"
        seq = cast(func.split_part(OrderReturn.return_number, "-", 3), Integer)
        last = await self.session.scalar(
            select(func.coalesce(func.max(seq), 0)).where(OrderReturn.return_number.like(f"{prefix}%"))
        )
        return f"{prefix}{(last or 0) + 1:04d}"

    async def _reload(self, rid: UUID) -> OrderReturn:
        r = await self.session.scalar(
            select(OrderReturn).where(OrderReturn.id == rid).execution_options(populate_existing=True)
        )
        if r is None:
            raise NotFoundError("Retour introuvable.")
        return r

    # --- client -------------------------------------------------------------------

    async def for_order(self, user: User, order_id: UUID) -> dict:
        order = await self._order_for(user, order_id)
        rows = list(await self.session.scalars(
            select(OrderReturn).where(OrderReturn.order_id == order.id).order_by(OrderReturn.created_at.desc())
        ))
        return {"eligibility": await self.eligibility(order), "returns": [serialize_return(r) for r in rows]}

    async def create(self, user: User, order_id: UUID, data: dict) -> dict:
        order = await self._order_for(user, order_id)
        elig = await self.eligibility(order)
        if not elig["can_return"]:
            raise BusinessRuleError(elig["reason"])
        reason = data["reason"]
        by_id = {ln["order_item_id"]: ln for ln in elig["lines"]}
        now = utcnow()
        in_window = now <= elig["deadline"]
        wanted = [(ln["order_item_id"], ln["quantity"]) for ln in data["lines"] if ln["quantity"] > 0]
        if not wanted:
            raise BusinessRuleError("Sélectionnez au moins une pièce à retourner.")
        guarantee = True
        for oid, qty in wanted:
            ln = by_id.get(oid)
            if ln is None:
                raise BusinessRuleError("Pièce inconnue dans cette commande.")
            if qty > ln["returnable_qty"]:
                raise BusinessRuleError(f"« {ln['designation']} » : {ln['returnable_qty']} au plus peuvent être retournées.")
            under_warranty = ln["warranty_until"] is not None and now <= ln["warranty_until"]
            if not in_window and not (reason == "defective" and under_warranty):
                raise BusinessRuleError(
                    f"« {ln['designation']} » : le délai de retour de {settings.RETURN_WINDOW_DAYS} jours est dépassé"
                    + (" (seule une pièce défectueuse sous garantie peut encore être retournée)." if under_warranty else ".")
                )
            if reason == "incompatible":
                guarantee = guarantee and ln["compatibility_guarantee"]
        if reason == "incompatible" and not (data.get("vehicle") or "").strip():
            raise BusinessRuleError("Indiquez le véhicule (marque, modèle, année) sur lequel la pièce devait être montée.")
        if reason == "other":
            guarantee = False
        if reason in ("defective", "other") and not (data.get("description") or "").strip():
            raise BusinessRuleError("Décrivez le problème en quelques mots.")

        ret = OrderReturn(
            return_number=await self._next_number(), order_id=order.id, client_id=order.client_id,
            user_id=user.id, reason=reason, guarantee=guarantee,
            vehicle=(data.get("vehicle") or "").strip() or None,
            description=(data.get("description") or "").strip() or None,
        )
        ret.lines = [OrderReturnLine(order_item_id=oid, quantity=qty) for oid, qty in wanted]
        self.session.add(ret)
        await self.session.flush()
        detail = ", ".join(f"{qty} × {by_id[oid]['designation']}" for oid, qty in wanted)
        body = f"Demande de retour {ret.return_number} — {REASON_LABELS[reason]} : {detail}."
        if ret.vehicle:
            body += f"\nVéhicule : {ret.vehicle}"
        if ret.description:
            body += f"\n{ret.description}"
        await post_message(self.session, order.client_id, body, role="client", sender_id=user.id, order_id=order.id)
        await self.session.commit()
        return serialize_return(await self._reload(ret.id))

    # --- admin --------------------------------------------------------------------

    async def admin_list(self, *, status: str | None, open_only: bool, page: int, limit: int) -> dict:
        stmt = select(OrderReturn)
        if status:
            stmt = stmt.where(OrderReturn.status == status)
        elif open_only:
            stmt = stmt.where(OrderReturn.status.in_(OPEN))
        total = await self.session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = list(await self.session.scalars(
            stmt.order_by(OrderReturn.created_at.desc()).offset((page - 1) * limit).limit(limit)
        ))
        counts = dict((await self.session.execute(
            select(OrderReturn.status, func.count()).group_by(OrderReturn.status)
        )).all())
        return {
            "items": [serialize_return(r, admin=True) for r in rows], "total": total, "page": page,
            "limit": limit, "pages": (total + limit - 1) // limit if limit else 1,
            "counts": {k: counts.get(k, 0) for k in STATUS_LABELS},
        }

    async def admin_for_order(self, order_id: UUID) -> list[dict]:
        rows = await self.session.scalars(
            select(OrderReturn).where(OrderReturn.order_id == order_id).order_by(OrderReturn.created_at.desc())
        )
        return [serialize_return(r, admin=True) for r in rows]

    async def act(self, admin: User, rid: UUID, data: dict) -> dict:
        r = await self._reload(rid)
        action, note = data["action"], (data.get("note") or "").strip() or None
        now = utcnow()
        if action == "approve":
            self._expect(r, "requested")
            r.status, r.decided_at = "approved", now
            if data.get("guarantee") is not None:
                r.guarantee = bool(data["guarantee"])
            body = (f"Retour {r.return_number} accepté ✅ Rapportez la pièce (dans son emballage si possible) "
                    "à notre comptoir ou remettez-la au livreur.")
            if r.guarantee:
                body += " Garantie appliquée : le retour est sans frais et vous serez remboursé intégralement."
        elif action == "reject":
            self._expect(r, "requested")
            if not note:
                raise BusinessRuleError("Indiquez le motif du refus.")
            r.status, r.decided_at = "rejected", now
            body = f"Retour {r.return_number} refusé. Motif : {note}"
        elif action == "receive":
            self._expect(r, "approved")
            r.status, r.received_at = "received", now
            if data.get("restock"):
                for ln in r.lines:
                    if ln.order_item.item_id:
                        item = await self.session.get(CatalogueItem, ln.order_item.item_id)
                        if item is not None:
                            item.stock_quantity = (item.stock_quantity or 0) + ln.quantity
                r.restocked = True
            body = f"Nous avons bien reçu la pièce du retour {r.return_number}. Nous revenons vers vous très vite."
        elif action == "resolve":
            self._expect(r, "received")
            resolution = data.get("resolution")
            if resolution not in ("refund", "exchange"):
                raise BusinessRuleError("Choisissez remboursement ou échange.")
            r.resolution, r.status, r.resolved_at = resolution, "resolved", now
            if resolution == "refund":
                value = serialize_return(r)["value_ttc"]
                amount = Decimal(str(data.get("refund_amount") if data.get("refund_amount") is not None else value))
                if amount <= 0 or amount > value:
                    raise BusinessRuleError(f"Le remboursement doit être compris entre 1 et {value:,.0f} FCFA.".replace(",", " "))
                r.refund_amount = amount
                body = f"Retour {r.return_number} clôturé : remboursement de {amount:,.0f} FCFA.".replace(",", " ")
                await self._maybe_refunded(r)
            else:
                body = f"Retour {r.return_number} clôturé : la pièce vous est échangée."
        else:
            raise BusinessRuleError("Action inconnue.")
        if note:
            r.admin_note = note
            if action != "reject":
                body += f"\n{note}"
        await post_message(self.session, r.client_id, body, role="admin", sender_id=admin.id, order_id=r.order_id)
        await self.session.commit()
        return serialize_return(await self._reload(r.id), admin=True)

    @staticmethod
    def _expect(r: OrderReturn, status: str) -> None:
        if r.status != status:
            raise BusinessRuleError(f"Action impossible : le retour est « {STATUS_LABELS[r.status].lower()} ».")

    async def _maybe_refunded(self, r: OrderReturn) -> None:
        """Commande intégralement remboursée → paiement « remboursé »."""
        order = r.order
        if order.payment_status != "paid":
            return
        refunded = await self.session.scalar(
            select(func.coalesce(func.sum(OrderReturn.refund_amount), 0))
            .where(OrderReturn.order_id == order.id, OrderReturn.id != r.id, OrderReturn.resolution == "refund")
        ) or 0
        total = _with_vat(sum((Decimal(it.unit_price) * it.quantity for it in order.items), Decimal("0")),
                          order.vat_applicable)
        if Decimal(refunded) + Decimal(r.refund_amount) >= total:
            order.payment_status = "refunded"

    async def open_count(self) -> int:
        return await self.session.scalar(
            select(func.count()).select_from(OrderReturn).where(OrderReturn.status.in_(("requested", "received")))
        ) or 0
