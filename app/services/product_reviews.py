"""Avis clients sur les pièces du catalogue (achats vérifiés uniquement)."""
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BusinessRuleError, NotFoundError
from app.models.catalogue import CatalogueItem
from app.models.sales import SalesClient
from app.models.shop import CatalogueOrder, CatalogueOrderItem, ProductReview
from app.models.user import User


def display_name(review: ProductReview) -> str:
    """Nom public discret : « Awa K. » (prénom + initiale), ou le nom du client professionnel."""
    raw = ((review.user.full_name if review.user else None) or review.client.name or "Client").strip()
    parts = raw.split()
    if len(parts) >= 2 and not raw.isupper() and parts[-1][0].isalpha():
        return f"{parts[0].capitalize()} {parts[-1][0].upper()}."
    return raw if len(raw) <= 30 else raw[:28] + "…"


def serialize_product_review(r: ProductReview, *, admin: bool = False, mine: bool = False) -> dict:
    data = {
        "id": r.id, "item_id": r.item_id, "rating": r.rating, "title": r.title, "comment": r.comment,
        "vehicle": r.vehicle, "author": display_name(r), "verified": r.order_id is not None,
        "admin_reply": r.admin_reply, "replied_at": r.replied_at,
        "created_at": r.created_at, "updated_at": r.updated_at, "mine": mine,
    }
    if admin or mine:
        data["is_hidden"] = r.is_hidden
    if admin:
        data.update(
            client={"id": r.client.id, "name": r.client.name},
            item={"id": r.item.id, "reference": r.item.reference, "designation": r.item.designation},
            order_number=r.order.order_number if r.order else None,
            order_id=r.order_id,
        )
    return data


class ProductReviewService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _item(self, item_id: UUID, *, published: bool = True) -> CatalogueItem:
        item = await self.session.get(CatalogueItem, item_id)
        if item is None or (published and not item.is_published):
            raise NotFoundError("Produit introuvable.")
        return item

    async def _purchase(self, client_id: UUID, item_id: UUID) -> UUID | None:
        """Dernière commande livrée du client contenant la pièce (preuve d'achat)."""
        return await self.session.scalar(
            select(CatalogueOrder.id)
            .join(CatalogueOrderItem, CatalogueOrderItem.order_id == CatalogueOrder.id)
            .where(CatalogueOrder.client_id == client_id, CatalogueOrder.status == "delivered",
                   CatalogueOrderItem.item_id == item_id)
            .order_by(CatalogueOrder.delivered_at.desc().nulls_last()).limit(1)
        )

    async def _mine(self, client_id: UUID, item_id: UUID) -> ProductReview | None:
        return await self.session.scalar(
            select(ProductReview).where(ProductReview.item_id == item_id, ProductReview.client_id == client_id)
        )

    async def _recompute(self, item_id: UUID) -> None:
        count, avg = (await self.session.execute(
            select(func.count(), func.avg(ProductReview.rating))
            .where(ProductReview.item_id == item_id, ProductReview.is_hidden.is_(False))
        )).one()
        item = await self.session.get(CatalogueItem, item_id)
        item.rating_count = count
        item.rating_avg = Decimal(avg).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if avg is not None else None

    # --- public (fiche produit) ------------------------------------------------

    async def for_product(self, item_id: UUID, user: User | None, *, rating: int | None, sort: str,
                          page: int, limit: int) -> dict:
        await self._item(item_id, published=user is None or user.role != "admin")
        visible = (ProductReview.item_id == item_id, ProductReview.is_hidden.is_(False))
        dist = dict((await self.session.execute(
            select(ProductReview.rating, func.count()).where(*visible).group_by(ProductReview.rating)
        )).all())
        count = sum(dist.values())
        avg = (sum(k * v for k, v in dist.items()) / count) if count else None

        stmt = select(ProductReview).where(*visible)
        if rating is not None:
            stmt = stmt.where(ProductReview.rating == rating)
        total = await self.session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        order = {
            "recent": (ProductReview.created_at.desc(),),
            "best": (ProductReview.rating.desc(), ProductReview.created_at.desc()),
            "worst": (ProductReview.rating.asc(), ProductReview.created_at.desc()),
        }.get(sort, (ProductReview.created_at.desc(),))
        rows = list(await self.session.scalars(stmt.order_by(*order).offset((page - 1) * limit).limit(limit)))

        mine = can_review = None
        client_id = user.client_id if user is not None else None
        if client_id and user.role == "client":
            own = await self._mine(client_id, item_id)
            mine = serialize_product_review(own, mine=True) if own else None
            can_review = own is None and (await self._purchase(client_id, item_id)) is not None
        return {
            "summary": {
                "count": count, "average": round(avg, 2) if avg is not None else None,
                "distribution": {str(n): dist.get(n, 0) for n in range(1, 6)},
            },
            "items": [
                serialize_product_review(r, mine=bool(client_id and r.client_id == client_id))
                for r in rows
            ],
            "total": total, "page": page, "limit": limit, "pages": (total + limit - 1) // limit if limit else 1,
            "my_review": mine, "can_review": bool(can_review),
        }

    # --- client -----------------------------------------------------------------

    async def save(self, user: User, item_id: UUID, data: dict) -> dict:
        if not user.client_id:
            raise NotFoundError("Produit introuvable.")
        await self._item(item_id, published=False)
        # Un avis publié est définitif : ni modification ni suppression.
        if await self._mine(user.client_id, item_id) is not None:
            raise BusinessRuleError("Vous avez déjà donné votre avis sur cette pièce : il ne peut plus être modifié.")
        order_id = await self._purchase(user.client_id, item_id)
        if order_id is None:
            raise BusinessRuleError("Seuls les clients ayant reçu cette pièce peuvent donner leur avis.")
        review = ProductReview(item_id=item_id, client_id=user.client_id, user_id=user.id,
                               order_id=order_id, rating=data["rating"])
        self.session.add(review)
        review.rating = data["rating"]
        review.title = (data.get("title") or "").strip() or None
        review.comment = (data.get("comment") or "").strip() or None
        review.vehicle = (data.get("vehicle") or "").strip() or None
        await self.session.flush()
        await self._recompute(item_id)
        await self.session.commit()
        return serialize_product_review(await self._reload(review.id), mine=True)

    async def delete(self, user: User, item_id: UUID) -> None:
        """Un avis publié est définitif (le vendeur peut seulement masquer un avis abusif)."""
        raise BusinessRuleError("Un avis publié ne peut pas être supprimé.")

    async def for_order(self, user: User, order_id: UUID) -> list[dict]:
        """Pièces d'une commande livrée, avec l'avis déjà donné par le client (page « Noter les pièces »)."""
        order = await self.session.get(CatalogueOrder, order_id)
        if order is None or order.client_id != user.client_id:
            raise NotFoundError("Commande introuvable.")
        ids = [it.item_id for it in order.items if it.item_id]
        mine = {
            r.item_id: r for r in await self.session.scalars(
                select(ProductReview).where(ProductReview.client_id == user.client_id, ProductReview.item_id.in_(ids))
            )
        } if ids else {}
        seen, out = set(), []
        for it in order.items:
            if it.item_id is None or it.item_id in seen:
                continue
            seen.add(it.item_id)
            r = mine.get(it.item_id)
            out.append({
                "item_id": it.item_id, "reference": it.reference, "designation": it.designation,
                "can_review": order.status == "delivered" and r is None,
                "review": serialize_product_review(r, mine=True) if r else None,
            })
        return out

    # --- admin ------------------------------------------------------------------

    async def admin_list(self, *, rating: int | None, max_rating: int | None, hidden: bool | None, replied: bool | None,
                         search: str | None, item_id: UUID | None, page: int, limit: int) -> tuple[list[dict], int]:
        stmt = select(ProductReview)
        if rating is not None:
            stmt = stmt.where(ProductReview.rating == rating)
        if max_rating is not None:
            stmt = stmt.where(ProductReview.rating <= max_rating)
        if hidden is not None:
            stmt = stmt.where(ProductReview.is_hidden.is_(hidden))
        if replied is not None:
            stmt = stmt.where(ProductReview.admin_reply.is_not(None) if replied else ProductReview.admin_reply.is_(None))
        if item_id is not None:
            stmt = stmt.where(ProductReview.item_id == item_id)
        if search:
            like = f"%{search.strip()}%"
            stmt = (
                stmt.join(CatalogueItem, CatalogueItem.id == ProductReview.item_id)
                .join(SalesClient, SalesClient.id == ProductReview.client_id)
                .where(CatalogueItem.reference.ilike(like) | CatalogueItem.designation.ilike(like)
                       | SalesClient.name.ilike(like) | ProductReview.comment.ilike(like)
                       | ProductReview.title.ilike(like))
            )
        total = await self.session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = list(await self.session.scalars(
            stmt.order_by(ProductReview.created_at.desc()).offset((page - 1) * limit).limit(limit)
        ))
        return [serialize_product_review(r, admin=True) for r in rows], total

    async def admin_summary(self) -> dict:
        count, avg = (await self.session.execute(
            select(func.count(), func.avg(ProductReview.rating)).where(ProductReview.is_hidden.is_(False))
        )).one()
        hidden = await self.session.scalar(
            select(func.count()).select_from(ProductReview).where(ProductReview.is_hidden.is_(True))
        ) or 0
        unanswered_low = await self.session.scalar(
            select(func.count()).select_from(ProductReview).where(
                ProductReview.is_hidden.is_(False), ProductReview.admin_reply.is_(None), ProductReview.rating <= 2,
            )
        ) or 0
        products = await self.session.scalar(
            select(func.count()).select_from(CatalogueItem).where(CatalogueItem.rating_count > 0)
        ) or 0
        return {
            "count": count, "average": round(float(avg), 2) if avg is not None else None,
            "hidden": hidden, "unanswered_low": unanswered_low, "products_rated": products,
        }

    async def _reload(self, review_id: UUID) -> ProductReview:
        return await self.session.scalar(
            select(ProductReview).where(ProductReview.id == review_id).execution_options(populate_existing=True)
        )

    async def _get(self, review_id: UUID) -> ProductReview:
        review = await self.session.get(ProductReview, review_id)
        if review is None:
            raise NotFoundError("Avis introuvable.")
        return review

    async def reply(self, review_id: UUID, reply: str | None) -> dict:
        review = await self._get(review_id)
        text = (reply or "").strip() or None
        review.admin_reply = text
        review.replied_at = func.now() if text else None
        await self.session.commit()
        return serialize_product_review(await self._reload(review.id), admin=True)

    async def set_hidden(self, review_id: UUID, hidden: bool) -> dict:
        """Masque un avis abusif (hors sujet, injurieux…) : il ne compte plus dans la note."""
        review = await self._get(review_id)
        review.is_hidden = hidden
        await self.session.flush()
        await self._recompute(review.item_id)
        await self.session.commit()
        return serialize_product_review(await self._reload(review.id), admin=True)
