"""Boutique : consultation du catalogue, panier et commandes des clients,
et gestion des commandes par l'admin (/catalogue-orders)."""
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.auth_deps import AdminOnly, ClientUser, ShopVisitor
from app.api.deps import SessionDep
from app.core.exceptions import NotFoundError
from app.core.pagination import PaginationDep
from app.schemas.common import Page, to_page
from app.schemas.shop import (
    BuyNow, CartAdd, CartCheckout, CartLines, CartRead, CartSet, FulfillmentChoice, OfferAccept, OfferCreate, OrderAdminRead, OrderConvert, OrderDiscount, OrderRead,
    OrderStatus, OrderStatusChange, ProductDetail, ProductSummary, ReviewInput, ReviewRead, ReviewReply,
    ReviewSummary, ShippingUpdate,
)
from app.services.sales_invoice_doc import build_invoice_pdf
from app.services.reviews import ReviewService
from app.services.shop import ShopService

router = APIRouter(prefix="/shop", tags=["boutique"])
admin_router = APIRouter(prefix="/catalogue-orders", tags=["boutique — admin"])


def get_service(session: SessionDep) -> ShopService:
    return ShopService(session)


ServiceDep = Annotated[ShopService, Depends(get_service)]


# Sans compte, le catalogue se lit page par page.
GUEST_PAGE_MAX = 100


# --- Produits ---------------------------------------------------------------

@router.get("/products", response_model=Page[ProductSummary])
async def list_products(
    service: ServiceDep,
    pagination: PaginationDep,
    user: ShopVisitor,
    search: Annotated[str | None, Query(max_length=255)] = None,
    brand_id: Annotated[UUID | None, Query()] = None,
    vehicle_model_id: Annotated[UUID | None, Query()] = None,
    year: Annotated[int | None, Query(ge=1950, le=2100)] = None,
    category: Annotated[str | None, Query(max_length=120)] = None,
    manufacturer: Annotated[str | None, Query(max_length=120)] = None,
    universal: Annotated[bool | None, Query()] = None,
    in_stock: Annotated[bool | None, Query()] = None,
    condition: Annotated[Literal["new", "used", "refurbished"] | None, Query()] = None,
):
    limit = pagination.limit if user else min(pagination.limit, GUEST_PAGE_MAX)
    items, total = await service.list_products(
        user=user, condition=condition,
        search=search, brand_id=brand_id, vehicle_model_id=vehicle_model_id, year=year,
        category=category, manufacturer=manufacturer, universal=universal, in_stock=in_stock,
        page=pagination.page, limit=limit,
    )
    return to_page(items, total=total, page=pagination.page, limit=limit)


@router.get("/vin/{vin}")
async def decode_vin(vin: str, session: SessionDep, _user: ShopVisitor):
    """Recherche par VIN (n° de châssis, champ « E » de la carte grise) : marque, année, modèles."""
    from app.services.vin import lookup
    return await lookup(session, vin)


@router.get("/facets")
async def shop_facets(service: ServiceDep, _user: ShopVisitor):
    """Catégories, fabricants, marques et modèles ayant des produits en vente."""
    return await service.facets()


@router.get("/models/{model_id}/categories")
async def model_categories(model_id: UUID, service: ServiceDep, _user: ShopVisitor):
    """Catégories (nombre de pièces, photo) des pièces compatibles avec un modèle."""
    return await service.model_categories(model_id)


@router.get("/products/{item_id}", response_model=ProductDetail)
async def get_product(item_id: UUID, service: ServiceDep, user: ShopVisitor):
    return await service.get_product(item_id, user)


# --- Panier -----------------------------------------------------------------

@router.get("/cart", response_model=CartRead)
async def get_cart(service: ServiceDep, user: ClientUser):
    return await service.get_cart(user)


@router.post("/cart/preview", response_model=CartRead)
async def preview_cart(payload: CartLines, service: ServiceDep):
    """Panier d'un visiteur sans compte, gardé sur son appareil : prix, stock et total. Rien n'est enregistré."""
    return await service.preview_cart(payload.quantities())


@router.post("/cart/merge", response_model=CartRead)
async def merge_cart(payload: CartLines, service: ServiceDep, user: ClientUser):
    """À la connexion : le panier du visiteur rejoint celui du compte."""
    return await service.merge_cart(user, payload.quantities())


@router.post("/cart/items", response_model=CartRead)
async def add_to_cart(payload: CartAdd, service: ServiceDep, user: ClientUser):
    """Ajoute au panier (s'additionne à la quantité déjà présente)."""
    return await service.add_to_cart(user, payload.item_id, payload.quantity)


@router.put("/cart/items/{item_id}", response_model=CartRead)
async def set_cart_quantity(item_id: UUID, payload: CartSet, service: ServiceDep, user: ClientUser):
    """Fixe la quantité d'une ligne (0 = retirer)."""
    return await service.set_cart_quantity(user, item_id, payload.quantity)


@router.delete("/cart/items/{item_id}", response_model=CartRead)
async def remove_from_cart(item_id: UUID, service: ServiceDep, user: ClientUser):
    return await service.remove_from_cart(user, item_id)


@router.delete("/cart", status_code=status.HTTP_204_NO_CONTENT)
async def clear_cart(service: ServiceDep, user: ClientUser):
    await service.clear_cart(user)


@router.post("/cart/checkout", response_model=OrderRead, status_code=status.HTTP_201_CREATED)
async def checkout(payload: CartCheckout, service: ServiceDep, user: ClientUser):
    """Valide le panier (ou les seuls `item_ids` cochés) : crée la commande et réserve le stock."""
    return await service.checkout(
        user, payload.notes, payload.address_id, fulfillment=payload.fulfillment,
        pickup_point_id=payload.pickup_point_id, payment_method=payload.payment_method,
        payment_operator=payload.payment_operator, item_ids=payload.item_ids,
    )


@router.post("/buy-now", response_model=OrderRead, status_code=status.HTTP_201_CREATED)
async def buy_now(payload: BuyNow, service: ServiceDep, user: ClientUser):
    """« Acheter maintenant » : commande une seule pièce et réserve le stock ; le panier n'est pas touché."""
    return await service.checkout(
        user, payload.notes, payload.address_id, fulfillment=payload.fulfillment,
        pickup_point_id=payload.pickup_point_id, payment_method=payload.payment_method,
        payment_operator=payload.payment_operator, buy_now=(payload.item_id, payload.quantity),
    )


# --- Commandes du client ------------------------------------------------------

@router.get("/orders", response_model=Page[OrderRead])
async def my_orders(
    service: ServiceDep, pagination: PaginationDep, user: ClientUser,
    status_: Annotated[OrderStatus | None, Query(alias="status")] = None,
):
    items, total = await service.list_orders(
        client_id=user.client_id, status=status_, page=pagination.page, limit=pagination.limit,
    )
    return to_page(items, total=total, page=pagination.page, limit=pagination.limit)


@router.get("/orders/{order_id}", response_model=OrderRead)
async def my_order(order_id: UUID, service: ServiceDep, user: ClientUser):
    return await service.get_order_for_client(user, order_id)


@router.post("/orders/{order_id}/cancel", response_model=OrderRead)
async def cancel_my_order(order_id: UUID, service: ServiceDep, user: ClientUser):
    """Annulation possible tant que la commande est en attente ; le stock est rendu."""
    return await service.cancel_by_client(user, order_id)


@router.post("/orders/{order_id}/accept-offer", response_model=OrderRead)
async def accept_offer(
    order_id: UUID, service: ServiceDep, user: ClientUser, payload: OfferAccept | None = None,
):
    """Accepte l'offre du vendeur : elle devient une commande au prix convenu (stock réservé)."""
    p = payload or OfferAccept()
    return await service.accept_offer(
        user, order_id, p.address_id, fulfillment=p.fulfillment,
        pickup_point_id=p.pickup_point_id, payment_method=p.payment_method,
        payment_operator=p.payment_operator,
    )


@router.put("/orders/{order_id}/fulfillment", response_model=OrderRead)
async def set_order_fulfillment(order_id: UUID, payload: FulfillmentChoice, service: ServiceDep, user: ClientUser):
    """Livraison ou retrait en point de retrait, et mode de paiement (commande en attente, non payée)."""
    return await service.set_fulfillment(
        user, order_id, fulfillment=payload.fulfillment, pickup_point_id=payload.pickup_point_id,
        payment_method=payload.payment_method, address_id=payload.address_id,
        payment_operator=payload.payment_operator,
    )


@router.post("/orders/{order_id}/decline-offer", response_model=OrderRead)
async def decline_offer(order_id: UUID, service: ServiceDep, user: ClientUser):
    return await service.decline_offer(user, order_id)


@router.get("/orders/{order_id}/invoice/pdf")
async def my_order_invoice_pdf(order_id: UUID, service: ServiceDep, user: ClientUser):
    """Facture de la commande (dernière version, remise négociée comprise)."""
    if user.client_id is None:
        raise NotFoundError("Commande introuvable.")
    return _invoice_response(await service.invoice_document(order_id, client_id=user.client_id))


def _invoice_response(inv: dict) -> Response:
    buffer = build_invoice_pdf(inv)
    return Response(
        content=buffer.getvalue(), media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{inv["invoice_number"]}.pdf"'},
    )


@router.post("/orders/{order_id}/received", response_model=OrderRead)
async def confirm_order_received(order_id: UUID, service: ServiceDep, user: ClientUser):
    """Le client confirme la réception du colis (aussi après le passage « livrée » par l'admin)."""
    return await service.confirm_received(user, order_id)


@router.put("/orders/{order_id}/review", response_model=OrderRead)
async def save_order_review(order_id: UUID, payload: ReviewInput, session: SessionDep, user: ClientUser):
    """Avis du client sur une commande livrée (modifiable tant que le vendeur n'a pas répondu)."""
    return await ReviewService(session).save(user, order_id, payload.model_dump())


# --- Admin : gestion des commandes -------------------------------------------

@admin_router.get("", response_model=Page[OrderAdminRead])
async def admin_list_orders(
    service: ServiceDep, pagination: PaginationDep, _user: AdminOnly,
    status_: Annotated[OrderStatus | None, Query(alias="status")] = None,
    client_id: Annotated[UUID | None, Query()] = None,
    search: Annotated[str | None, Query(max_length=120, description="N° de commande, client, suivi ou code de retrait")] = None,
    fulfillment: Annotated[Literal["delivery", "pickup"] | None, Query()] = None,
    pickup_point_id: Annotated[UUID | None, Query()] = None,
):
    items, total = await service.list_orders(
        client_id=client_id, status=status_, search=search, admin=True,
        fulfillment=fulfillment, pickup_point_id=pickup_point_id,
        page=pagination.page, limit=pagination.limit,
    )
    return to_page(items, total=total, page=pagination.page, limit=pagination.limit)


@admin_router.get("/reviews", response_model=Page[ReviewRead])
async def admin_list_reviews(
    session: SessionDep, pagination: PaginationDep, _user: AdminOnly,
    rating: Annotated[int | None, Query(ge=1, le=5)] = None,
    replied: Annotated[bool | None, Query()] = None,
    search: Annotated[str | None, Query(max_length=120)] = None,
):
    items, total = await ReviewService(session).list(
        rating=rating, replied=replied, search=search, page=pagination.page, limit=pagination.limit,
    )
    return to_page(items, total=total, page=pagination.page, limit=pagination.limit)


@admin_router.get("/reviews/summary", response_model=ReviewSummary)
async def admin_reviews_summary(session: SessionDep, _user: AdminOnly):
    return await ReviewService(session).summary()


@admin_router.put("/{order_id}/review/reply", response_model=ReviewRead)
async def admin_reply_review(order_id: UUID, payload: ReviewReply, session: SessionDep, user: AdminOnly):
    """Réponse publique du vendeur à l'avis du client (annoncée dans le fil de la commande)."""
    return await ReviewService(session).reply(user, order_id, payload.reply)


@admin_router.get("/{order_id}", response_model=OrderAdminRead)
async def admin_get_order(order_id: UUID, service: ServiceDep, _user: AdminOnly):
    return await service.get_order_admin(order_id)


@admin_router.post("/{order_id}/status", response_model=OrderAdminRead)
async def admin_change_status(
    order_id: UUID, payload: OrderStatusChange, service: ServiceDep, _user: AdminOnly
):
    """en attente → confirmée → expédiée → livrée ; annulation (stock rendu) avant expédition."""
    return await service.change_status(
        order_id, payload.status, admin_notes=payload.admin_notes,
        estimated_delivery_date=payload.estimated_delivery_date,
        carrier=payload.carrier, courier_name=payload.courier_name,
        courier_phone=payload.courier_phone, courier_vehicle=payload.courier_vehicle,
    )


@admin_router.put("/{order_id}/shipping", response_model=OrderAdminRead)
async def admin_update_shipping(
    order_id: UUID, payload: ShippingUpdate, service: ServiceDep, _user: AdminOnly
):
    """Infos du livreur (le n° de suivi, généré à l'expédition, ne change pas)."""
    return await service.update_shipping(
        order_id, carrier=payload.carrier, courier_name=payload.courier_name,
        courier_phone=payload.courier_phone, courier_vehicle=payload.courier_vehicle,
    )


@admin_router.post("/offers", response_model=OrderAdminRead, status_code=status.HTTP_201_CREATED)
async def admin_create_offer(payload: OfferCreate, service: ServiceDep, user: AdminOnly):
    """Offre de prix négociée dans une discussion : le client l'accepte ou la refuse."""
    return await service.create_offer(
        user, payload.conversation_id,
        [(l.item_id, l.quantity, l.unit_price) for l in payload.lines], payload.message,
    )


@admin_router.post("/{order_id}/discount", response_model=OrderAdminRead)
async def admin_apply_discount(
    order_id: UUID, payload: OrderDiscount, service: ServiceDep, user: AdminOnly
):
    """Remise négociée : nouveaux prix par ligne → nouvelle facture annoncée au client."""
    return await service.apply_discount(
        order_id, user, {l.line_id: l.unit_price for l in payload.lines}, payload.message
    )


@admin_router.get("/{order_id}/invoice/pdf")
async def admin_order_invoice_pdf(order_id: UUID, service: ServiceDep, _user: AdminOnly):
    return _invoice_response(await service.invoice_document(order_id))


@admin_router.post("/{order_id}/convert", response_model=OrderAdminRead)
async def admin_convert_to_sale(
    order_id: UUID, payload: OrderConvert, service: ServiceDep, _user: AdminOnly
):
    """Crée la vente correspondante (module ventes) pour BL, facture et encaissements."""
    return await service.convert_to_sale(order_id, vat_applicable=payload.vat_applicable)
