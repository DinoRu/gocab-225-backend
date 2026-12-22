"""Boutique : consultation du catalogue par les clients, panier, commandes.

Stock : réservé (décrémenté) au moment de la commande, rendu si elle est annulée.
Les lignes de commande figent prix, désignation et délai au moment de la commande.
"""
import secrets
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from sqlalchemy import Integer, and_, cast, func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.db import constraint_name
from app.core.exceptions import BusinessRuleError, ConflictError, NotFoundError
from app.core.pagination import paginate
from app.core.tax import VAT_RATE, vat_amount
from app.models.catalogue import CatalogueFitment, CatalogueItem, CataloguePhoto
from app.models.messaging import Conversation, ConversationMessage
from app.models.vehicle_brand import VehicleBrand
from app.models.vehicle_model import VehicleModel
from app.models.sales import SalesClient, SalesOrder, SalesOrderItem
from app.models.shop import CartItem, CatalogueOrder, CatalogueOrderItem, OrderReview
from app.models.user import User
from app.services.conversations import post_message
from app.services import pricing, push
from app.services.catalogue import CatalogueService, _photo_urls, serialize_item, serialize_summary
from app.services.sales import SalesOrderService
from app.models.pickup_point import PickupPoint
from app.services.pickup_points import check_fulfillment, serialize_pickup_point
from app.services import pickup_qr

# Transitions autorisées (admin), selon le mode de remise. Le client ne peut qu'annuler une commande « pending ».
#  - livraison : en attente → confirmée → expédiée (payée uniquement) → livrée
#  - retrait   : en attente → confirmée → prête au retrait → retirée (remise au comptoir avec le code,
#                voir PickupFlowService.handover ; jamais par simple changement de statut)
TRANSITIONS = {
    "offered": {"cancelled"},          # offre de prix : le vendeur peut la retirer
    "pending": {"confirmed", "cancelled"},
    "confirmed": {"shipped", "cancelled"},
    "shipped": {"delivered"},
    "ready": set(),
    "delivered": set(),
    "cancelled": set(),
}
PICKUP_TRANSITIONS = {
    **TRANSITIONS,
    "confirmed": {"ready", "cancelled"},
    "shipped": {"ready"},              # anciennes commandes « expédiées vers le point »
    "ready": {"cancelled"},            # non retirée : annulation, stock rendu
}
STATUS_LABELS = {
    "offered": "offre en attente de réponse", "pending": "en attente", "confirmed": "confirmée", "shipped": "expédiée",
    "ready": "prête au retrait", "delivered": "livrée", "cancelled": "annulée",
}
PICKUP_CODE_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"  # sans 0/O ni 1/I


def allowed_transitions(order: CatalogueOrder) -> set[str]:
    table = PICKUP_TRANSITIONS if order.fulfillment == "pickup" else TRANSITIONS
    return table[order.status]


def status_label(order: CatalogueOrder, status: str | None = None) -> str:
    status = status or order.status
    if status == "delivered" and order.fulfillment == "pickup":
        return "retirée"
    return STATUS_LABELS[status]


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)  # UTC naïf, comme now() SQL


def payment_due(payment_method: str) -> datetime | None:
    """Échéance de paiement Mobile Money (aucune pour les espèces, payées au retrait ou au livreur)."""
    if payment_method != "mobile_money":
        return None
    return utcnow() + timedelta(hours=settings.ORDER_PAYMENT_TIMEOUT_HOURS)


def pickup_deadline(order: CatalogueOrder) -> datetime | None:
    """Date limite de retrait d'une commande prête et non payée (annulée ensuite)."""
    if order.status != "ready" or order.ready_at is None or order.payment_status == "paid":
        return None
    return order.ready_at + timedelta(days=settings.PICKUP_EXPIRY_DAYS)


def _ttc(ht: Decimal | None) -> Decimal | None:
    return None if ht is None else Decimal(ht) + vat_amount(Decimal(ht))


# Pré-commande : au-delà du stock, on commande au fournisseur pour le client, dans cette limite.
PREORDER_MAX = 20


def _orderable(item: CatalogueItem) -> bool:
    """Commandable : en stock, ou en pré-commande (rupture : commandée au fournisseur)."""
    return item.is_published and item.price is not None


def _backorder(item: CatalogueItem, quantity: int) -> int:
    """Pièces qui manquent en stock pour cette quantité (pré-commande)."""
    return max(0, quantity - max(0, item.stock_quantity))


def _thumb(item: CatalogueItem) -> str | None:
    return _photo_urls(item.photos[0].id)[1] if item.photos else None


def serialize_product(item: CatalogueItem, *, pro: bool = False) -> dict:
    base = serialize_summary(item)
    best_pro = pricing.pro_from(item)
    return {
        "id": item.id, "reference": item.reference, "designation": item.designation,
        "manufacturer": item.manufacturer, "category": item.category,
        "brands": base["brands"], "is_universal": base["is_universal"],
        "thumbnail_url": base["thumbnail_url"],
        "price": item.price, "price_ttc": _ttc(item.price),
        "stock_quantity": item.stock_quantity, "delivery_days": item.delivery_days,
        "orderable": _orderable(item),
        "rating_avg": item.rating_avg, "rating_count": item.rating_count,
        "condition": item.condition, "condition_grade": item.condition_grade,
        "warranty_days": item.warranty_days,
        # Prix pro : montants réservés aux pros ; les autres voient seulement les remises (%).
        "pro_price_from_ttc": _ttc(best_pro) if pro else None,
        "price_tiers": pricing.serialize_tiers(item) if pro else None,
        "pro_discounts": pricing.tier_discounts(item),
        "pro_max_discount_pct": pricing.max_discount_pct(item),
        "viewer_is_pro": pro,
    }


def serialize_product_detail(item: CatalogueItem, *, pro: bool = False) -> dict:
    full = serialize_item(item)
    return {
        **serialize_product(item, pro=pro),
        "condition_notes": item.condition_notes,
        "description": item.description,
        "specs": full["specs"],
        "fitments": full["fitments"],
        "cross_references": full["cross_references"],
        "photos": full["photos"],
    }


def invoice_number(order: CatalogueOrder) -> str:
    """FAC-AAAA-0001 pour CMD-AAAA-0001 ; chaque remise accordée produit une nouvelle facture (-R1, -R2…)."""
    base = order.order_number.replace("CMD-", "FAC-", 1)
    return f"{base}-R{order.invoice_revision}" if order.invoice_revision else base


def _with_vat(ht: Decimal, vat_applicable: bool) -> Decimal:
    return Decimal(ht) + vat_amount(Decimal(ht)) if vat_applicable else Decimal(ht)


def _granted_ht(price: Decimal, list_ht: Decimal, vat_applicable: bool) -> Decimal:
    """Prix accordé saisi tel que vu par le client (TTC si TVA) → prix HT stocké.
    Le prix catalogue TTC affiché (TVA arrondie au FCFA) redonne exactement le prix catalogue HT."""
    if not vat_applicable:
        return Decimal(price).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if Decimal(price) == _with_vat(list_ht, True):
        return Decimal(list_ht)
    return (Decimal(price) / (1 + VAT_RATE)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _order_totals(order: CatalogueOrder) -> tuple[Decimal, Decimal]:
    """(total TTC, remise négociée) — sans toucher aux colonnes rafraîchies par la base."""
    total = sum((Decimal(it.unit_price) * it.quantity for it in order.items), Decimal("0"))
    listed = sum(
        (Decimal(it.list_unit_price if it.list_unit_price is not None else it.unit_price) * it.quantity
         for it in order.items),
        Decimal("0"),
    )
    ttc = _with_vat(total, order.vat_applicable)
    return ttc, _with_vat(listed, order.vat_applicable) - ttc




def review_editable(review) -> bool:
    """Un avis publié est définitif : le client ne peut ni le modifier ni le supprimer."""
    return False


def serialize_review(review, order: CatalogueOrder) -> dict:
    return {
        "id": review.id, "order_id": order.id, "order_number": order.order_number,
        "client": {"id": order.client.id, "name": order.client.name},
        "fulfillment": order.fulfillment,
        "rating": review.rating, "delivery_rating": review.delivery_rating,
        "product_rating": review.product_rating, "comment": review.comment,
        "admin_reply": review.admin_reply, "replied_at": review.replied_at,
        "created_at": review.created_at, "updated_at": review.updated_at,
        "editable": review_editable(review),
    }


def serialize_order(order: CatalogueOrder, *, admin: bool = False) -> dict:
    lines = []
    total = Decimal("0")
    list_total = Decimal("0")
    for it in order.items:
        line_total = Decimal(it.unit_price) * it.quantity
        list_price = Decimal(it.list_unit_price) if it.list_unit_price is not None else Decimal(it.unit_price)
        total += line_total
        list_total += list_price * it.quantity
        line = {
            "id": it.id,
            "item_id": it.item_id, "reference": it.reference, "designation": it.designation,
            "quantity": it.quantity, "unit_price": it.unit_price, "line_total": line_total,
            "delivery_days": it.delivery_days,
            "backorder_quantity": it.backorder_quantity or 0,
            # Prix avant remise (HT), seulement si une remise s'applique à la ligne.
            "list_unit_price": list_price if list_price > Decimal(it.unit_price) else None,
            # Montants TTC (application client : prix affichés toutes taxes comprises).
            "unit_price_ttc": _ttc(it.unit_price) if order.vat_applicable else Decimal(it.unit_price),
            "line_total_ttc": _ttc(line_total) if order.vat_applicable else line_total,
            "condition": it.condition, "condition_grade": it.condition_grade, "warranty_days": it.warranty_days,
            "thumbnail_url": _thumb(it.item) if it.item is not None else None,
        }
        if admin:
            line["purchase_price"] = it.purchase_price
        lines.append(line)
    vat = vat_amount(total) if order.vat_applicable else Decimal("0")
    data = {
        "id": order.id, "order_number": order.order_number, "status": order.status,
        "order_date": order.order_date, "estimated_delivery_date": order.estimated_delivery_date,
        "client": {"id": order.client.id, "name": order.client.name},
        "placed_by": (order.user.full_name or order.user.username) if order.user else None,
        "notes": order.notes,
        "carrier": order.carrier, "tracking_number": order.tracking_number,
        "courier_name": order.courier_name, "courier_phone": order.courier_phone,
        "courier_vehicle": order.courier_vehicle,
        "shipped_at": order.shipped_at, "delivered_at": order.delivered_at,
        "received_by_client": order.received_by_client,
        "client_received_at": order.client_received_at,
        "review": serialize_review(order.review, order) if order.review else None,
        "can_review": order.status == "delivered",
        "payment_due_at": order.payment_due_at if order.payment_status != "paid" else None,
        "ready_at": order.ready_at,
        "pickup_deadline": pickup_deadline(order),
        "delivery_address": order.delivery_address, "delivery_phone": order.delivery_phone,
        "lines": lines,
        "is_preorder": any(ln["backorder_quantity"] for ln in lines),
        "total_ht": total, "vat": vat, "total_ttc": total + vat,
        # Remise négociée (TTC si TVA) : prix catalogue − prix accordé.
        "discount": _with_vat(list_total, order.vat_applicable) - (total + vat),
        "invoice_number": invoice_number(order),
        "invoice_revision": order.invoice_revision, "pro_pricing": order.pro_pricing,
        "invoice_revised_at": order.invoice_revised_at,
        "vat_applicable": order.vat_applicable,
        "fulfillment": order.fulfillment,
        "pickup_point": serialize_pickup_point(order.pickup_point),
        "payment_method": order.payment_method,
        "payment_operator": order.payment_operator,
        "payment_status": order.payment_status,
        "paid_at": order.paid_at, "paid_amount": order.paid_amount,
        "payments": [
            {
                "id": p.id, "provider": p.provider, "transaction_id": p.transaction_id,
                "amount": p.amount, "currency": p.currency, "status": p.status,
                "operator": p.operator, "operator_reference": p.operator_reference,
                "created_at": p.created_at, "updated_at": p.updated_at,
                **({"message": p.message} if admin else {}),
            }
            for p in order.payments if p.status != "cancelled" or admin
        ],
        "created_at": order.created_at, "updated_at": order.updated_at,
    }
    if admin:
        data.update(admin_notes=order.admin_notes, converted_sale_id=order.converted_sale_id)
    elif order.status == "ready":
        # Le code n'est montré qu'au client : le vendeur doit le lui demander au comptoir.
        data["pickup_code"] = order.pickup_code
        if order.pickup_code:
            text = pickup_qr.payload(order.order_number, order.pickup_code)
            data["pickup_qr"] = {"payload": text, "modules": list(pickup_qr.modules(text))}
    return data


@dataclass(frozen=True)
class _Line:
    """Ligne commandée hors panier (achat immédiat d'une pièce)."""
    item_id: UUID
    quantity: int


class ShopService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.catalogue = CatalogueService(session)

    # --- produits ----------------------------------------------------------

    async def is_pro(self, user: User | None) -> bool:
        """Compte pro validé (garage, flotte…) : accès aux prix par quantité."""
        if user is None:
            return False         # visiteur sans compte
        if user.role == "admin":
            return True          # aperçu de la boutique : le vendeur voit aussi les prix pro
        if user.client_id is None:
            return False
        status = await self.session.scalar(select(SalesClient.pro_status).where(SalesClient.id == user.client_id))
        return status == "approved"

    async def list_products(self, *, user: User | None = None, **filters):
        pro = await self.is_pro(user)
        return await self.catalogue.list_items(
            published=True, serializer=lambda i: serialize_product(i, pro=pro), **filters
        )

    async def facets(self) -> dict:
        """Filtres de la boutique, limités aux produits publiés."""
        published = CatalogueItem.is_published.is_(True)
        cats = await self.session.scalars(
            select(CatalogueItem.category).where(published, CatalogueItem.category.is_not(None))
            .distinct().order_by(CatalogueItem.category)
        )
        mans = await self.session.scalars(
            select(CatalogueItem.manufacturer).where(published, CatalogueItem.manufacturer.is_not(None))
            .distinct().order_by(CatalogueItem.manufacturer)
        )
        # Toutes les marques et tous les modèles (vitrine), avec le nombre de pièces publiées.
        item_count = func.count(func.distinct(CatalogueItem.id))
        per_model = dict((await self.session.execute(
            select(CatalogueFitment.vehicle_model_id, item_count)
            .join(CatalogueItem, CatalogueItem.id == CatalogueFitment.item_id)
            .where(published).group_by(CatalogueFitment.vehicle_model_id)
        )).all())
        per_brand = dict((await self.session.execute(
            select(VehicleModel.brand_id, item_count)
            .join(CatalogueFitment, CatalogueFitment.vehicle_model_id == VehicleModel.id)
            .join(CatalogueItem, CatalogueItem.id == CatalogueFitment.item_id)
            .where(published).group_by(VehicleModel.brand_id)
        )).all())
        universal = await self.session.scalar(
            select(func.count()).select_from(CatalogueItem)
            .where(published, ~CatalogueItem.fitments.any())
        )
        total = await self.session.scalar(select(func.count()).select_from(CatalogueItem).where(published))
        all_brands = await self.session.scalars(
            select(VehicleBrand).where(VehicleBrand.name.is_not(None)).order_by(VehicleBrand.name)
        )
        all_models = await self.session.scalars(select(VehicleModel).order_by(VehicleModel.name))
        by_brand: dict = {}
        for m in all_models:
            by_brand.setdefault(m.brand_id, []).append({
                "id": m.id, "name": m.name, "photo_url": m.photo_url,
                "thumbnail_url": m.thumbnail_url, "photo_credit": m.photo_credit,
                "photo_source_url": m.photo_source_url, "product_count": per_model.get(m.id, 0),
            })
        brands = [
            {"id": b.id, "name": b.name, "logo_url": b.logo_url,
             "product_count": per_brand.get(b.id, 0), "models": by_brand.get(b.id, [])}
            for b in all_brands
        ]
        conditions = dict((await self.session.execute(
            select(CatalogueItem.condition, func.count()).where(published).group_by(CatalogueItem.condition)
        )).all())
        return {
            "categories": list(cats), "manufacturers": list(mans), "brands": brands,
            "category_cards": await self._category_cards(published),
            "universal_count": universal or 0, "total_count": total or 0,
            "conditions": {k: conditions.get(k, 0) for k in ("new", "used", "refurbished")},
        }

    async def model_categories(self, model_id: UUID) -> list[dict]:
        """Catégories des pièces publiées montées sur ce modèle (catalogue par véhicule)."""
        if await self.session.get(VehicleModel, model_id) is None:
            raise NotFoundError("Modèle introuvable.")
        fits = CatalogueItem.fitments.any(CatalogueFitment.vehicle_model_id == model_id)
        return await self._category_cards(and_(CatalogueItem.is_published.is_(True), fits))

    async def _category_cards(self, published) -> list[dict]:
        """Catégories avec leur nombre de pièces et une photo représentative (application mobile).

        Photo : celle d'une pièce de la catégorie, la photo principale d'abord, puis la pièce
        la mieux fournie en stock ; null si aucune pièce de la catégorie n'a de photo.
        """
        counts = dict((await self.session.execute(
            select(CatalogueItem.category, func.count())
            .where(published, CatalogueItem.category.is_not(None)).group_by(CatalogueItem.category)
        )).all())
        photos = dict((await self.session.execute(
            select(CatalogueItem.category, CataloguePhoto.id)
            .join(CataloguePhoto, CataloguePhoto.item_id == CatalogueItem.id)
            .where(published, CatalogueItem.category.is_not(None))
            .distinct(CatalogueItem.category)
            .order_by(
                CatalogueItem.category, CataloguePhoto.is_primary.desc(),
                CatalogueItem.stock_quantity.desc(), CataloguePhoto.position,
            )
        )).all())
        return [
            {"name": name, "product_count": n,
             "image_url": _photo_urls(photos[name])[1] if name in photos else None}
            for name, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ]

    async def get_product(self, item_id: UUID, user: User | None = None) -> dict:
        item = await self.catalogue._load(item_id)
        if not item.is_published:
            raise NotFoundError("Produit introuvable.")
        pro = await self.is_pro(user)
        return serialize_product_detail(item, pro=pro)

    # --- panier ------------------------------------------------------------

    async def _published_item(self, item_id: UUID) -> CatalogueItem:
        item = await self.session.get(CatalogueItem, item_id)
        if item is None or not item.is_published:
            raise NotFoundError("Produit introuvable.")
        if item.price is None:
            raise BusinessRuleError("Ce produit n'a pas de prix : contactez le vendeur.")
        return item

    def _check_qty(self, item: CatalogueItem, quantity: int) -> None:
        # Au-delà du stock : pré-commande, limitée (au-delà, l'équipe fait un devis).
        if _backorder(item, quantity) > PREORDER_MAX:
            raise BusinessRuleError(
                f"« {item.designation} » : {max(0, item.stock_quantity)} en stock et jusqu'à {PREORDER_MAX} "
                "en pré-commande. Pour plus, écrivez à l'équipe Kickas."
            )

    async def get_cart(self, user: User) -> dict:
        rows = list(await self.session.scalars(
            select(CartItem).where(CartItem.user_id == user.id)
            .options(selectinload(CartItem.item).selectinload(CatalogueItem.photos))
            .order_by(CartItem.created_at)
        ))
        return self._serialize_cart([(r.item, r.quantity) for r in rows], await self.is_pro(user))

    async def preview_cart(self, quantities: dict[UUID, int]) -> dict:
        """Panier d'un visiteur sans compte ; une pièce supprimée du catalogue en disparaît."""
        items = await self._items_by_id(quantities)
        return self._serialize_cart([(items[i], q) for i, q in quantities.items() if i in items], False)

    async def merge_cart(self, user: User, quantities: dict[UUID, int]) -> dict:
        """Ajoute le panier du visiteur à celui du compte. Pièce dans les deux : la plus grande quantité,
        pour qu'un envoi répété (réseau coupé) ne double rien. Les pièces qui ne se vendent plus sont ignorées."""
        current = dict((await self.session.execute(
            select(CartItem.item_id, CartItem.quantity).where(CartItem.user_id == user.id)
        )).all())
        items = await self._items_by_id(quantities)
        for item_id, quantity in quantities.items():
            item = items.get(item_id)
            if item is None or not _orderable(item):
                continue
            wanted = min(quantity, max(0, item.stock_quantity) + PREORDER_MAX)
            if wanted > current.get(item_id, 0):
                await self._upsert(user.id, item_id, wanted)
        return await self.get_cart(user)

    async def _items_by_id(self, ids) -> dict[UUID, CatalogueItem]:
        rows = await self.session.scalars(
            select(CatalogueItem).where(CatalogueItem.id.in_(list(ids))).options(selectinload(CatalogueItem.photos))
        )
        return {item.id: item for item in rows}

    @staticmethod
    def _serialize_cart(rows: list[tuple[CatalogueItem, int]], pro: bool) -> dict:
        lines, total, max_days, ok, has_preorder = [], Decimal("0"), None, bool(rows), False
        saved = Decimal("0")
        for it, quantity in rows:
            issue = None
            if not it.is_published:
                issue = "Produit retiré de la vente."
            elif it.price is None:
                issue = "Prix non disponible."
            elif _backorder(it, quantity) > PREORDER_MAX:
                issue = f"Pré-commande limitée à {PREORDER_MAX} pièces."
            available = issue is None
            backorder = _backorder(it, quantity) if available else 0
            has_preorder = has_preorder or backorder > 0
            ok = ok and available
            price = pricing.unit_price(it, quantity, pro)
            line_total = price * quantity if price is not None else None
            if available:
                total += line_total
                if price is not None and price < Decimal(it.price):
                    saved += (Decimal(it.price) - price) * quantity
                if it.delivery_days is not None:
                    max_days = max(max_days or 0, it.delivery_days)
            nxt = pricing.next_tier(it, quantity) if pro else None
            lines.append({
                "item_id": it.id, "reference": it.reference, "designation": it.designation,
                "thumbnail_url": _thumb(it), "unit_price": price, "quantity": quantity,
                "list_unit_price": it.price if price is not None and price < Decimal(it.price) else None,
                "next_tier": nxt if nxt and nxt["price"] < (price or 0) else None,
                "condition": it.condition, "condition_grade": it.condition_grade,
                "line_total": line_total, "stock_quantity": max(0, it.stock_quantity),
                "backorder_quantity": backorder,
                "unit_price_ttc": _ttc(price), "line_total_ttc": _ttc(line_total),
                "list_unit_price_ttc": _ttc(it.price) if price is not None and price < Decimal(it.price) else None,
                "delivery_days": it.delivery_days, "available": available, "issue": issue,
            })
        vat = vat_amount(total)
        return {
            "is_pro": pro, "pro_savings_ttc": saved + vat_amount(saved),
            "lines": lines, "item_count": sum(q for _, q in rows),
            "total_ht": total, "vat": vat, "total_ttc": total + vat,
            "estimated_delivery_days": max_days, "can_checkout": ok, "has_preorder": has_preorder,
        }

    async def add_to_cart(self, user: User, item_id: UUID, quantity: int) -> dict:
        item = await self._published_item(item_id)
        current = await self.session.scalar(
            select(CartItem.quantity).where(CartItem.user_id == user.id, CartItem.item_id == item_id)
        ) or 0
        self._check_qty(item, current + quantity)
        await self._upsert(user.id, item_id, current + quantity)
        return await self.get_cart(user)

    async def set_cart_quantity(self, user: User, item_id: UUID, quantity: int) -> dict:
        if quantity == 0:
            return await self.remove_from_cart(user, item_id)
        item = await self._published_item(item_id)
        self._check_qty(item, quantity)
        await self._upsert(user.id, item_id, quantity)
        return await self.get_cart(user)

    async def _upsert(self, user_id: UUID, item_id: UUID, quantity: int) -> None:
        stmt = insert(CartItem).values(user_id=user_id, item_id=item_id, quantity=quantity)
        stmt = stmt.on_conflict_do_update(
            constraint="uq_cart_items_user_item",
            set_={"quantity": quantity, "updated_at": func.now()},
        )
        await self.session.execute(stmt)
        await self.session.commit()

    async def remove_from_cart(self, user: User, item_id: UUID) -> dict:
        row = await self.session.scalar(
            select(CartItem).where(CartItem.user_id == user.id, CartItem.item_id == item_id)
        )
        if row is not None:
            await self.session.delete(row)
            await self.session.commit()
        return await self.get_cart(user)

    async def clear_cart(self, user: User) -> None:
        for row in await self.session.scalars(select(CartItem).where(CartItem.user_id == user.id)):
            await self.session.delete(row)
        await self.session.commit()

    # --- commande ----------------------------------------------------------

    async def _fulfillment(
        self, fulfillment: str, pickup_point_id: UUID | None, payment_method: str,
    ) -> PickupPoint | None:
        point = await self.session.get(PickupPoint, pickup_point_id) if pickup_point_id else None
        check_fulfillment(fulfillment, point, payment_method)
        return point if fulfillment == "pickup" else None

    async def checkout(
        self, user: User, notes: str | None, address_id: UUID | None = None, *,
        fulfillment: str = "delivery", pickup_point_id: UUID | None = None,
        payment_method: str = "mobile_money", payment_operator: str | None = None,
        buy_now: tuple[UUID, int] | None = None, item_ids: list[UUID] | None = None,
    ) -> dict:
        """Crée une commande à partir du panier, ou d'une seule pièce (`buy_now` = (pièce, quantité)).

        « Acheter maintenant » ne lit ni ne vide le panier : le client garde ses autres articles.
        """
        if user.client_id is None:
            raise BusinessRuleError("Votre compte n'est rattaché à aucune fiche client.")
        point = await self._fulfillment(fulfillment, pickup_point_id, payment_method)
        # Adresse de livraison : celle choisie, sinon l'adresse par défaut (copiée sur la commande).
        from app.services.account import AccountService, format_address
        accounts = AccountService(self.session)
        address = (
            await accounts.get_address(user, address_id) if address_id
            else await accounts.default_address(user.client_id)
        )
        if buy_now is not None:
            cart = [_Line(item_id=buy_now[0], quantity=buy_now[1])]
        else:
            q = select(CartItem).where(CartItem.user_id == user.id)
            if item_ids is not None:                           # seulement les articles cochés
                q = q.where(CartItem.item_id.in_(item_ids))
            cart = list(await self.session.scalars(q))
        if not cart:
            raise BusinessRuleError(
                "Aucun des articles choisis n'est dans votre panier." if item_ids else "Votre panier est vide."
            )

        # Verrouille les fiches (ordre stable → pas d'interblocage) : pas de survente
        # si deux clients commandent la même pièce au même moment.
        ids = sorted(c.item_id for c in cart)
        items = {
            i.id: i for i in await self.session.scalars(
                select(CatalogueItem).where(CatalogueItem.id.in_(ids))
                .order_by(CatalogueItem.id).with_for_update()
                .execution_options(populate_existing=True)
            )
        }
        problems = []
        for c in cart:
            it = items.get(c.item_id)
            if it is None or not it.is_published or it.price is None:
                problems.append(f"{it.designation if it else 'Produit'} : n'est plus en vente.")
            elif _backorder(it, c.quantity) > PREORDER_MAX:
                problems.append(f"{it.designation} : pré-commande limitée à {PREORDER_MAX} pièces.")
        if problems:
            await self.session.rollback()
            raise ConflictError("Commande impossible. " + " ".join(problems))
        # Figé avant la réservation : ce qui manque en stock part en pré-commande.
        backorders = {c.item_id: _backorder(items[c.item_id], c.quantity) for c in cart}

        today = date.today()
        number = await self._next_order_number()
        max_days = max((items[c.item_id].delivery_days or 0 for c in cart), default=0)
        pro = await self.is_pro(user)

        order = CatalogueOrder(
            order_number=number,
            user_id=user.id, client_id=user.client_id, status="pending",
            order_date=today, estimated_delivery_date=today + timedelta(days=max_days),
            notes=(notes or "").strip() or None,
            delivery_address=format_address(address) if address and not point else None,
            delivery_phone=address.phone if address else None,
            fulfillment=fulfillment, pickup_point_id=point.id if point else None,
            payment_method=payment_method,
            payment_operator=payment_operator if payment_method == "mobile_money" else None,
            payment_due_at=payment_due(payment_method), pro_pricing=pro,
            items=[
                CatalogueOrderItem(
                    item_id=it.id, reference=it.reference, designation=it.designation,
                    quantity=c.quantity, unit_price=price,
                    list_unit_price=it.price if price < Decimal(it.price) else None,  # prix pro
                    purchase_price=it.purchase_price, delivery_days=it.delivery_days,
                    condition=it.condition, condition_grade=it.condition_grade,
                    warranty_days=it.warranty_days, backorder_quantity=backorders[it.id],
                )
                for c in cart
                for it in [items[c.item_id]]
                for price in [pricing.unit_price(it, c.quantity, pro)]
            ],
        )
        for c in cart:
            # Réservation de ce qui est en rayon ; le reste est commandé au fournisseur.
            items[c.item_id].stock_quantity -= c.quantity - backorders[c.item_id]
            if buy_now is None:
                await self.session.delete(c)                   # vide le panier
        self.session.add(order)
        await self.session.commit()
        return serialize_order(await self._load_order(order.id))

    async def _next_order_number(self) -> str:
        """Numérotation CMD-AAAA-0001 sérialisée par verrou transactionnel (jusqu'au commit)."""
        await self.session.execute(text("SELECT pg_advisory_xact_lock(hashtext('catalogue_orders_number'))"))
        prefix = f"CMD-{date.today().year}-"
        seq = cast(func.split_part(CatalogueOrder.order_number, "-", 3), Integer)
        last = await self.session.scalar(
            select(func.coalesce(func.max(seq), 0)).where(CatalogueOrder.order_number.like(f"{prefix}%"))
        )
        return f"{prefix}{(last or 0) + 1:04d}"

    async def _load_order(self, order_id: UUID, *, lock: bool = False) -> CatalogueOrder:
        stmt = select(CatalogueOrder).where(CatalogueOrder.id == order_id) \
            .execution_options(populate_existing=True)
        if lock:
            stmt = stmt.with_for_update(of=CatalogueOrder)
        order = await self.session.scalar(stmt)
        if order is None:
            raise NotFoundError("Commande introuvable.")
        return order

    async def list_orders(self, *, client_id=None, user_id=None, status=None, search=None,
                          page: int, limit: int, admin: bool = False,
                          fulfillment: str | None = None, pickup_point_id: UUID | None = None):
        stmt = select(CatalogueOrder)
        if fulfillment:
            stmt = stmt.where(CatalogueOrder.fulfillment == fulfillment)
        if pickup_point_id is not None:
            stmt = stmt.where(CatalogueOrder.pickup_point_id == pickup_point_id)
        if user_id is not None:
            stmt = stmt.where(CatalogueOrder.user_id == user_id)
        if client_id is not None:
            stmt = stmt.where(CatalogueOrder.client_id == client_id)
        if status:
            stmt = stmt.where(CatalogueOrder.status == status)
        if search:
            # QR code de retrait scanné dans la recherche : on cherche par son code.
            number, scanned_code = pickup_qr.parse(search)
            if number is not None:
                search = scanned_code
            like = f"%{search.strip()}%"
            stmt = stmt.join(SalesClient).where(
                CatalogueOrder.order_number.ilike(like) | SalesClient.name.ilike(like)
                | CatalogueOrder.tracking_number.ilike(like)
                | (CatalogueOrder.pickup_code == search.strip().upper())
            )
        stmt = stmt.order_by(CatalogueOrder.created_at.desc())
        orders, total = await paginate(self.session, stmt, page=page, limit=limit)
        return [serialize_order(o, admin=admin) for o in orders], total

    async def get_order_for_client(self, user: User, order_id: UUID) -> dict:
        order = await self._load_order(order_id)
        # Un client ne voit que les commandes de SA fiche client.
        if order.client_id != user.client_id:
            raise NotFoundError("Commande introuvable.")
        return serialize_order(order)

    async def get_order_admin(self, order_id: UUID) -> dict:
        return serialize_order(await self._load_order(order_id), admin=True)

    async def _restore_stock(self, order: CatalogueOrder) -> None:
        for it in order.items:
            # Seules les pièces prises en rayon y retournent (pas la part en pré-commande).
            reserved = it.quantity - (it.backorder_quantity or 0)
            if it.item_id is not None and reserved > 0:
                await self.session.execute(
                    update(CatalogueItem).where(CatalogueItem.id == it.item_id)
                    .values(stock_quantity=CatalogueItem.stock_quantity + reserved)
                )

    async def set_fulfillment(
        self, user: User, order_id: UUID, *, fulfillment: str, pickup_point_id: UUID | None,
        payment_method: str, address_id: UUID | None = None, payment_operator: str | None = None,
    ) -> dict:
        """Change le mode de remise / de paiement tant que la commande est en attente et non payée."""
        from app.services.account import AccountService, format_address
        order = await self._load_order(order_id, lock=True)
        if user.client_id is None or order.client_id != user.client_id:
            raise NotFoundError("Commande introuvable.")
        if order.status != "pending" or order.payment_status in ("paid", "refunded"):
            raise BusinessRuleError("Le mode de retrait ne peut plus être modifié : contactez le vendeur.")
        if order.payment_status == "pending" and payment_method == "cash":
            raise BusinessRuleError("Un paiement Mobile Money est en cours pour cette commande.")
        point = await self._fulfillment(fulfillment, pickup_point_id, payment_method)
        order.fulfillment = fulfillment
        order.pickup_point_id = point.id if point else None
        order.payment_method = payment_method
        order.payment_operator = payment_operator if payment_method == "mobile_money" else None
        if payment_method != "mobile_money":
            order.payment_due_at = None
        elif order.payment_due_at is None:
            order.payment_due_at = payment_due(payment_method)
        if point is None:
            accounts = AccountService(self.session)
            address = (
                await accounts.get_address(user, address_id) if address_id
                else await accounts.default_address(user.client_id)
            )
            order.delivery_address = format_address(address) if address else None
            order.delivery_phone = address.phone if address else order.delivery_phone
        else:
            order.delivery_address = None
        await self.session.commit()
        return serialize_order(await self._load_order(order_id))

    async def cancel_by_client(self, user: User, order_id: UUID) -> dict:
        order = await self._load_order(order_id, lock=True)
        if order.client_id != user.client_id:
            raise NotFoundError("Commande introuvable.")
        if order.payment_status == "paid":
            raise BusinessRuleError("Commande déjà payée : contactez le vendeur pour l'annuler.")
        if order.status != "pending":
            raise BusinessRuleError(
                f"Commande {status_label(order)} : annulation impossible, contactez le vendeur."
            )
        order.status = "cancelled"
        await self._restore_stock(order)
        push.silence(self.session, order.id)  # le client l'a fait lui-même : pas de notification
        await self.session.commit()
        return serialize_order(await self._load_order(order_id))

    async def update_shipping(self, order_id: UUID, *, carrier: str | None, courier_name: str,
                              courier_phone: str, courier_vehicle: str | None) -> dict:
        """Correction des infos du livreur (sans changer le statut ; le n° de suivi reste)."""
        order = await self._load_order(order_id, lock=True)
        if order.status not in ("shipped", "delivered"):
            raise BusinessRuleError("Les infos du livreur se renseignent au passage « expédiée ».")
        self._set_courier(order, carrier=carrier, courier_name=courier_name,
                          courier_phone=courier_phone, courier_vehicle=courier_vehicle)
        await self.session.commit()
        return serialize_order(await self._load_order(order_id), admin=True)

    async def confirm_received(self, user: User, order_id: UUID) -> dict:
        """Le client confirme avoir reçu son colis (même si l'admin l'a déjà marquée livrée)."""
        order = await self._load_order(order_id, lock=True)
        if order.client_id != user.client_id:
            raise NotFoundError("Commande introuvable.")
        if order.received_by_client:
            raise BusinessRuleError("Vous avez déjà confirmé la réception de cette commande.")
        if order.fulfillment == "pickup" and order.status != "delivered":
            raise BusinessRuleError(
                "Commande à retirer : présentez votre code de retrait au comptoir, "
                "la remise est enregistrée par le vendeur."
            )
        if order.status not in ("shipped", "delivered"):
            raise BusinessRuleError(
                f"Commande {status_label(order)} : confirmation de réception impossible."
            )
        if order.status != "delivered":
            order.status = "delivered"
            order.delivered_at = func.now()  # même horloge que created_at (serveur SQL)
        # Livrée par l'admin ou non : le client confirme lui-même, ce qui ouvre l'avis.
        order.received_by_client = True
        order.client_received_at = func.now()
        push.silence(self.session, order.id)
        await self.session.commit()
        return serialize_order(await self._load_order(order_id))

    async def _new_tracking_number(self) -> str:
        """N° de suivi unique : GC-AAMMJJ-XXXXX (sans caractères ambigus 0/O, 1/I)."""
        alphabet = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
        for _ in range(10):
            code = f"GC-{date.today():%y%m%d}-" + "".join(secrets.choice(alphabet) for _ in range(5))
            taken = await self.session.scalar(
                select(func.count()).select_from(CatalogueOrder).where(CatalogueOrder.tracking_number == code)
            )
            if not taken:
                return code
        raise ConflictError("Génération du n° de suivi impossible, réessayez.")

    async def _post_in_order_thread(
        self, order: CatalogueOrder, body: str, *, role: str, user: User | None = None,
    ) -> None:
        """Message automatique dans la discussion du client, rattaché à la commande."""
        await post_message(
            self.session, order.client_id, body, role=role, sender_id=user.id if user else None,
            order_id=order.id,
        )

    async def _notify_shipped(self, order: CatalogueOrder) -> None:
        """Message automatique au client (fil de la commande) : livreur et n° de suivi."""
        where = (
            f"vers le point de retrait « {order.pickup_point.name} »"
            if order.fulfillment == "pickup" and order.pickup_point else "pour livraison"
        )
        lines = [
            f"Votre commande {order.order_number} est expédiée {where}.",
            f"N° de suivi : {order.tracking_number}",
            f"Livreur : {order.courier_name} — {order.courier_phone}"
            + (f" ({order.courier_vehicle})" if order.courier_vehicle else ""),
        ]
        if order.carrier:
            lines.append(f"Service : {order.carrier}")
        if order.fulfillment != "pickup" and order.payment_method == "cash" and order.payment_status != "paid":
            from app.services.payments import payable_amount
            amount = f"{int(payable_amount(order)):,}".replace(",", " ")
            lines.append(f"À régler en espèces au livreur : {amount} FCFA.")
        await self._post_in_order_thread(order, "\n".join(lines), role="admin")

    async def _new_pickup_code(self) -> str:
        """Code de retrait à 6 caractères, unique parmi les commandes."""
        for _ in range(10):
            code = "".join(secrets.choice(PICKUP_CODE_ALPHABET) for _ in range(6))
            taken = await self.session.scalar(
                select(func.count()).select_from(CatalogueOrder).where(CatalogueOrder.pickup_code == code)
            )
            if not taken:
                return code
        raise ConflictError("Génération du code de retrait impossible, réessayez.")

    @staticmethod
    def pickup_point_lines(order: CatalogueOrder) -> list[str]:
        p = order.pickup_point
        if p is None:
            return []
        lines = [f"Point de retrait : {p.name}" + (f" — {p.area}, {p.city}" if p.area else f" — {p.city}")]
        if p.address:
            lines.append(f"Pour s'y rendre : {p.address}")
        if p.opening_hours:
            lines.append(f"Horaires : {p.opening_hours}")
        if p.phone:
            lines.append(f"Téléphone : {p.phone}")
        return lines

    async def _notify_ready(self, order: CatalogueOrder) -> None:
        """Message au client : commande prête, code de retrait, point, montant à régler sur place."""
        from app.services.payments import payable_amount
        lines = [
            f"Votre commande {order.order_number} est prête au retrait.",
            f"Code de retrait : {order.pickup_code}",
            "Présentez ce code au comptoir (la personne qui retire peut être un proche muni du code).",
            "",
            *self.pickup_point_lines(order),
            "",
        ]
        if order.payment_status == "paid":
            lines.append("Votre commande est déjà payée : rien à régler sur place.")
        else:
            amount = f"{int(payable_amount(order)):,}".replace(",", " ")
            lines.append(f"À régler en espèces au retrait : {amount} FCFA.")
            lines.append(
                f"Sans retrait sous {settings.PICKUP_EXPIRY_DAYS} jours, la commande sera annulée."
            )
        await self._post_in_order_thread(order, "\n".join(lines), role="admin")

    @staticmethod
    def _set_courier(order: CatalogueOrder, *, carrier, courier_name, courier_phone, courier_vehicle) -> None:
        name = (courier_name or "").strip()
        phone = (courier_phone or "").strip()
        if len(name) < 2 or len(phone) < 6:
            raise BusinessRuleError("Renseignez le nom et le téléphone du livreur.")
        order.courier_name = name
        order.courier_phone = phone
        order.courier_vehicle = (courier_vehicle or "").strip() or None
        order.carrier = (carrier or "").strip() or None

    async def change_status(self, order_id: UUID, new_status: str, *, admin_notes=None,
                            estimated_delivery_date=None, carrier=None, courier_name=None,
                            courier_phone=None, courier_vehicle=None) -> dict:
        order = await self._load_order(order_id, lock=True)
        if new_status not in allowed_transitions(order):
            if order.fulfillment == "pickup" and new_status == "delivered":
                raise BusinessRuleError(
                    "Une commande en retrait passe « retirée » à la remise au comptoir, avec le code du client."
                )
            if order.fulfillment == "pickup" and new_status == "shipped":
                raise BusinessRuleError("Commande en retrait : passez-la « prête au retrait ».")
            raise BusinessRuleError(
                f"Passage « {status_label(order)} » → « {status_label(order, new_status)} » impossible."
            )
        cash_on_delivery = order.fulfillment != "pickup" and order.payment_method == "cash"
        if new_status == "shipped" and order.payment_status != "paid" and not cash_on_delivery:
            raise BusinessRuleError("Commande non payée : l'expédition est possible une fois le paiement reçu.")
        if new_status == "delivered" and order.payment_status != "paid" and cash_on_delivery:
            raise BusinessRuleError(
                "Paiement à la livraison : enregistrez d'abord les espèces reçues par le livreur "
                "(« Encaisser en espèces »)."
            )
        if order.status == "offered":  # une offre ne réserve pas de stock ; on prévient le client
            await self._reply_in_offer_thread(
                order, None, f"Offre {invoice_number(order)} retirée par le vendeur.", role="admin",
            )
        elif new_status == "cancelled":
            await self._restore_stock(order)
        order.status = new_status
        if new_status == "shipped":
            self._set_courier(order, carrier=carrier, courier_name=courier_name,
                              courier_phone=courier_phone, courier_vehicle=courier_vehicle)
            if not order.tracking_number:
                order.tracking_number = await self._new_tracking_number()
            order.shipped_at = func.now()  # même horloge que created_at (serveur SQL)
            await self._notify_shipped(order)
        elif new_status == "ready":
            order.pickup_code = await self._new_pickup_code()
            order.ready_at = utcnow()
            order.pickup_reminded_at = None
            await self._notify_ready(order)
        elif new_status == "delivered":
            order.delivered_at = func.now()  # même horloge que created_at (serveur SQL)
        if admin_notes is not None:
            order.admin_notes = admin_notes.strip() or None
        if estimated_delivery_date is not None:
            order.estimated_delivery_date = estimated_delivery_date
        await self.session.commit()
        return serialize_order(await self._load_order(order_id), admin=True)

    # --- remise négociée / facture client --------------------------------------

    async def apply_discount(
        self, order_id: UUID, admin: User, prices: dict[UUID, Decimal], message: str | None = None,
    ) -> dict:
        """Applique les prix négociés (TTC si la commande est soumise à TVA, sinon HT) et émet
        une nouvelle facture, annoncée au client dans le fil de la commande."""
        order = await self._load_order(order_id, lock=True)
        if order.status not in ("pending", "confirmed"):
            raise BusinessRuleError(
                f"Commande {status_label(order)} : la remise n'est possible qu'avant l'expédition."
            )
        if order.converted_sale_id is not None:
            raise BusinessRuleError(
                "Cette commande est déjà convertie en vente : appliquez la remise depuis le module Ventes."
            )
        lines = {it.id: it for it in order.items}
        unknown = set(prices) - set(lines)
        if unknown:
            raise NotFoundError("Ligne de commande introuvable.")
        before, _ = _order_totals(order)
        changed = False
        for line_id, price in prices.items():
            it = lines[line_id]
            list_ht = Decimal(it.list_unit_price if it.list_unit_price is not None else it.unit_price)
            if price <= 0:
                raise BusinessRuleError(f"{it.designation} : le prix doit être supérieur à 0.")
            ht = _granted_ht(price, list_ht, order.vat_applicable)
            if ht > list_ht:
                raise BusinessRuleError(
                    f"{it.designation} : le prix accordé dépasse le prix catalogue (une remise ne peut que baisser le prix)."
                )
            if ht != Decimal(it.unit_price):
                it.list_unit_price = list_ht
                it.unit_price = ht
                changed = True
        if not changed:
            raise BusinessRuleError("Aucun prix n'a changé : la facture reste identique.")
        order.invoice_revision += 1
        order.invoice_revised_at = datetime.now(timezone.utc).replace(tzinfo=None)  # UTC, comme now() SQL
        total_after, discount_after = _order_totals(order)
        number = invoice_number(order)

        # Annonce dans la discussion du client, rattachée à la commande.
        fmt = lambda v: f"{int(Decimal(v).quantize(Decimal('1'), rounding=ROUND_HALF_UP)):,}".replace(",", " ") + " FCFA"
        body = (
            f"Nouvelle facture {number} : le total de la commande {order.order_number} "
            f"passe de {fmt(before)} à {fmt(total_after)}"
            + (f" (remise de {fmt(discount_after)})." if discount_after > 0 else ".")
        )
        if message and message.strip():
            body += "\n\n" + message.strip()
        await post_message(
            self.session, order.client_id, body, role="admin", sender_id=admin.id,
            order_id=order.id, kind="invoice",
        )
        await self.session.commit()
        return serialize_order(await self._load_order(order_id), admin=True)

    # --- offre de prix depuis la messagerie --------------------------------------

    async def _offer_message(self, order: CatalogueOrder) -> ConversationMessage | None:
        return await self.session.scalar(
            select(ConversationMessage).where(
                ConversationMessage.order_id == order.id, ConversationMessage.kind == "offer",
            ).order_by(ConversationMessage.created_at.desc()).limit(1)
        )

    async def create_offer(
        self, admin: User, conversation_id: UUID, lines: list[tuple[UUID, int, Decimal]],
        message: str | None = None,
    ) -> dict:
        """Offre de prix négociée dans une discussion : facture proposée au client, qui l'accepte
        (elle devient une commande) ou la refuse. Le stock n'est réservé qu'à l'acceptation.
        `lines` : (fiche, quantité, prix unitaire accordé TTC)."""
        conv = await self.session.get(Conversation, conversation_id)
        if conv is None:
            raise NotFoundError("Conversation introuvable.")
        if not lines:
            raise BusinessRuleError("Ajoutez au moins une pièce à l'offre.")
        ids = [i for i, _, _ in lines]
        if len(set(ids)) != len(ids):
            raise BusinessRuleError("Une même pièce figure deux fois dans l'offre.")
        items = {i.id: i for i in await self.session.scalars(select(CatalogueItem).where(CatalogueItem.id.in_(ids)))}
        vat_applicable = True  # comme les commandes passées en ligne
        order_items, problems = [], []
        for item_id, qty, price in lines:
            it = items.get(item_id)
            if it is None or it.price is None:
                raise NotFoundError("Pièce introuvable ou sans prix de vente.")
            if qty <= 0:
                raise BusinessRuleError(f"{it.designation} : quantité invalide.")
            if price <= 0:
                raise BusinessRuleError(f"{it.designation} : le prix doit être supérieur à 0.")
            if qty > it.stock_quantity:
                problems.append(f"{it.designation} : {it.stock_quantity} en stock, {qty} proposé(s).")
            list_ht = Decimal(it.price)
            ht = _granted_ht(price, list_ht, vat_applicable)
            if ht > list_ht:
                raise BusinessRuleError(f"{it.designation} : le prix proposé dépasse le prix catalogue.")
            order_items.append(CatalogueOrderItem(
                item_id=it.id, reference=it.reference, designation=it.designation, quantity=qty,
                unit_price=ht, list_unit_price=list_ht if ht < list_ht else None,
                purchase_price=it.purchase_price, delivery_days=it.delivery_days,
            ))
        if problems:
            raise ConflictError("Stock insuffisant. " + " ".join(problems))

        today = date.today()
        max_days = max((items[i].delivery_days or 0 for i in ids), default=0)
        order = CatalogueOrder(
            order_number=await self._next_order_number(),
            user_id=None, client_id=conv.client_id, status="offered", order_date=today,
            estimated_delivery_date=today + timedelta(days=max_days), vat_applicable=vat_applicable,
            items=order_items,
        )
        self.session.add(order)
        await self.session.flush()
        total, discount = _order_totals(order)
        fmt = lambda v: f"{int(Decimal(v).quantize(Decimal('1'), rounding=ROUND_HALF_UP)):,}".replace(",", " ") + " FCFA"
        body = f"Offre {invoice_number(order)} : {len(order_items)} pièce(s) pour {fmt(total)}"
        body += f" au lieu de {fmt(total + discount)} (remise de {fmt(discount)})." if discount > 0 else "."
        body += " Acceptez-la pour passer commande au prix convenu."
        if message and message.strip():
            body += "\n\n" + message.strip()
        self.session.add(ConversationMessage(
            conversation_id=conv.id, sender_id=admin.id, sender_role="admin", body=body,
            kind="offer", order_id=order.id,
        ))
        conv.last_message_at = func.now()
        conv.admin_last_read_at = func.now()
        await self.session.commit()
        return serialize_order(await self._load_order(order.id), admin=True)

    async def _client_offer(self, user: User, order_id: UUID) -> CatalogueOrder:
        order = await self._load_order(order_id, lock=True)
        if user.client_id is None or order.client_id != user.client_id:
            raise NotFoundError("Offre introuvable.")
        if order.status != "offered":
            raise BusinessRuleError(
                "Cette offre a déjà été traitée." if order.status != "cancelled"
                else "Cette offre n'est plus valable (refusée ou retirée par le vendeur)."
            )
        return order

    async def _reply_in_offer_thread(
        self, order: CatalogueOrder, user: User | None, body: str, *, role: str = "client",
    ) -> None:
        """Message automatique dans la discussion où l'offre a été faite."""
        msg = await self._offer_message(order)
        if msg is None:
            return
        conv = await self.session.get(Conversation, msg.conversation_id)
        self.session.add(ConversationMessage(
            conversation_id=conv.id, sender_id=user.id if user else None, sender_role=role,
            body=body, order_id=order.id,
        ))
        conv.last_message_at = func.now()
        if role == "client":
            conv.client_last_read_at = func.now()
        else:
            conv.admin_last_read_at = func.now()

    async def accept_offer(
        self, user: User, order_id: UUID, address_id: UUID | None = None, *,
        fulfillment: str = "delivery", pickup_point_id: UUID | None = None,
        payment_method: str = "mobile_money", payment_operator: str | None = None,
    ) -> dict:
        """Le client accepte l'offre : elle devient une commande « en attente » (stock réservé)."""
        from app.services.account import AccountService, format_address
        order = await self._client_offer(user, order_id)
        point = await self._fulfillment(fulfillment, pickup_point_id, payment_method)
        accounts = AccountService(self.session)
        address = (
            await accounts.get_address(user, address_id) if address_id
            else await accounts.default_address(user.client_id)
        )
        ids = sorted(it.item_id for it in order.items if it.item_id)
        items = {
            i.id: i for i in await self.session.scalars(
                select(CatalogueItem).where(CatalogueItem.id.in_(ids))
                .order_by(CatalogueItem.id).with_for_update()
                .execution_options(populate_existing=True)
            )
        }
        problems = []
        for it in order.items:
            ci = items.get(it.item_id)
            if ci is None:
                problems.append(f"{it.designation} : n'est plus disponible.")
            elif it.quantity > ci.stock_quantity:
                problems.append(f"{it.designation} : {ci.stock_quantity} disponible(s), {it.quantity} prévu(s).")
        if problems:
            await self.session.rollback()
            raise ConflictError("Offre impossible à accepter. " + " ".join(problems) + " Contactez le vendeur.")
        for it in order.items:
            items[it.item_id].stock_quantity -= it.quantity     # réservation
        order.status = "pending"
        order.user_id = user.id
        order.order_date = date.today()
        order.delivery_address = format_address(address) if address and not point else None
        order.fulfillment = fulfillment
        order.pickup_point_id = point.id if point else None
        order.payment_method = payment_method
        order.payment_operator = payment_operator if payment_method == "mobile_money" else None
        order.payment_due_at = payment_due(payment_method)
        order.delivery_phone = address.phone if address else None
        await self._reply_in_offer_thread(
            order, user, f"J'accepte l'offre {invoice_number(order)} : commande {order.order_number} passée.",
        )
        await self.session.commit()
        return serialize_order(await self._load_order(order_id))

    async def decline_offer(self, user: User, order_id: UUID) -> dict:
        order = await self._client_offer(user, order_id)
        order.status = "cancelled"
        await self._reply_in_offer_thread(order, user, f"Je refuse l'offre {invoice_number(order)}.")
        push.silence(self.session, order.id)
        await self.session.commit()
        return serialize_order(await self._load_order(order_id))

    async def invoice_document(self, order_id: UUID, *, client_id: UUID | None = None) -> dict:
        """Données de la facture client (format attendu par build_invoice_pdf)."""
        order = await self._load_order(order_id)
        if client_id is not None and order.client_id != client_id:
            raise NotFoundError("Commande introuvable.")
        if order.status == "cancelled":
            raise BusinessRuleError("Commande annulée : pas de facture.")
        data = serialize_order(order)
        return {
            "invoice_number": data["invoice_number"],
            "invoice_date": (order.invoice_revised_at.date() if order.invoice_revised_at else order.order_date)
            .strftime("%d/%m/%Y"),
            "client_name": order.client.name,
            "order_number": order.order_number,
            "vat_applicable": order.vat_applicable,
            "items": [
                {
                    "designation": f"{l['reference']} — {l['designation']}",
                    "quantity": l["quantity"], "sale_price": l["unit_price"], "line_total": l["line_total"],
                    "list_price": l["list_unit_price"],
                }
                for l in data["lines"]
            ],
            "total_ht": data["total_ht"], "vat_amount": data["vat"], "total_ttc": data["total_ttc"],
            "discount": data["discount"],
        }

    async def convert_to_sale(self, order_id: UUID, *, vat_applicable: bool | None) -> dict:
        """Crée la vente correspondante dans le module ventes (BL, facture, encaissements)."""
        order = await self._load_order(order_id, lock=True)
        if order.converted_sale_id is not None:
            raise ConflictError("Cette commande a déjà été convertie en vente.")
        if order.status in ("offered", "pending", "cancelled"):
            raise BusinessRuleError("Seule une commande confirmée (ou plus) peut être convertie en vente.")
        vat = order.vat_applicable if vat_applicable is None else vat_applicable
        # Une seule transaction (verrou gardé jusqu'au commit) : pas de double conversion.
        sale_id = uuid.uuid4()
        sale = SalesOrder(
            id=sale_id,
            sale_number=await SalesOrderService(self.session)._next_number(date.today().year),
            client_id=order.client_id,
            sale_date=date.today(),
            vat_applicable=vat,
            notes=f"Commande catalogue {order.order_number}" + (f" — {order.notes}" if order.notes else ""),
            items=[
                SalesOrderItem(
                    designation=f"{it.reference} — {it.designation}"[:255],
                    quantity=it.quantity, unit="pièce",
                    purchase_price=it.purchase_price or Decimal("0"),
                    sale_price=it.unit_price,
                )
                for it in order.items
            ],
        )
        self.session.add(sale)
        order.converted_sale_id = sale_id
        order.vat_applicable = vat
        try:
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            if constraint_name(exc) == "uq_sales_orders_number":
                raise ConflictError("Numéro de vente déjà pris, réessayez.") from exc
            raise
        return serialize_order(await self._load_order(order_id), admin=True)
