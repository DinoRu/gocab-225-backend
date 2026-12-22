"""Avis clients sur les pièces : lecture publique (boutique), dépôt par les acheteurs, modération admin."""
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, status

from app.api.auth_deps import AdminOnly, ClientUser, ShopVisitor
from app.api.deps import SessionDep
from app.core.pagination import PaginationDep
from app.schemas.common import Page, to_page
from app.schemas.shop import (
    OrderProductReview, ProductReviewAdminSummary, ProductReviewInput, ProductReviewRead, ProductReviewReply,
    ProductReviewsPage, ProductReviewVisibility,
)
from app.services.product_reviews import ProductReviewService

router = APIRouter(prefix="/shop", tags=["boutique — avis produits"])
admin_router = APIRouter(prefix="/product-reviews", tags=["avis produits — admin"])


@router.get("/products/{item_id}/reviews", response_model=ProductReviewsPage)
async def product_reviews(
    item_id: UUID, session: SessionDep, pagination: PaginationDep, user: ShopVisitor,
    rating: Annotated[int | None, Query(ge=1, le=5)] = None,
    sort: Annotated[Literal["recent", "best", "worst"], Query()] = "recent",
):
    """Note moyenne, répartition et avis visibles ; indique si le client connecté peut noter la pièce."""
    return await ProductReviewService(session).for_product(
        item_id, user, rating=rating, sort=sort, page=pagination.page, limit=pagination.limit,
    )


@router.put("/products/{item_id}/review", response_model=ProductReviewRead)
async def save_product_review(item_id: UUID, payload: ProductReviewInput, session: SessionDep, user: ClientUser):
    """Avis du client sur une pièce qu'il a reçue (un avis par pièce, modifiable)."""
    return await ProductReviewService(session).save(user, item_id, payload.model_dump())


@router.delete("/products/{item_id}/review", status_code=status.HTTP_204_NO_CONTENT)
async def delete_product_review(item_id: UUID, session: SessionDep, user: ClientUser):
    await ProductReviewService(session).delete(user, item_id)


@router.get("/orders/{order_id}/product-reviews", response_model=list[OrderProductReview])
async def order_product_reviews(order_id: UUID, session: SessionDep, user: ClientUser):
    """Pièces d'une commande avec l'avis déjà donné : pour « Noter les pièces »."""
    return await ProductReviewService(session).for_order(user, order_id)


@admin_router.get("", response_model=Page[ProductReviewRead])
async def admin_product_reviews(
    session: SessionDep, pagination: PaginationDep, _user: AdminOnly,
    rating: Annotated[int | None, Query(ge=1, le=5)] = None,
    max_rating: Annotated[int | None, Query(ge=1, le=5)] = None,
    hidden: Annotated[bool | None, Query()] = None,
    replied: Annotated[bool | None, Query()] = None,
    item_id: Annotated[UUID | None, Query()] = None,
    search: Annotated[str | None, Query(max_length=120)] = None,
):
    items, total = await ProductReviewService(session).admin_list(
        rating=rating, max_rating=max_rating, hidden=hidden, replied=replied, search=search, item_id=item_id,
        page=pagination.page, limit=pagination.limit,
    )
    return to_page(items, total=total, page=pagination.page, limit=pagination.limit)


@admin_router.get("/summary", response_model=ProductReviewAdminSummary)
async def admin_product_reviews_summary(session: SessionDep, _user: AdminOnly):
    return await ProductReviewService(session).admin_summary()


@admin_router.put("/{review_id}/reply", response_model=ProductReviewRead)
async def admin_reply_product_review(review_id: UUID, payload: ProductReviewReply, session: SessionDep, _user: AdminOnly):
    """Réponse publique du vendeur, affichée sous l'avis (vide = retirer la réponse)."""
    return await ProductReviewService(session).reply(review_id, payload.reply)


@admin_router.put("/{review_id}/visibility", response_model=ProductReviewRead)
async def admin_product_review_visibility(
    review_id: UUID, payload: ProductReviewVisibility, session: SessionDep, _user: AdminOnly,
):
    """Masquer / réafficher un avis (il ne compte plus dans la note quand il est masqué)."""
    return await ProductReviewService(session).set_hidden(review_id, payload.hidden)
