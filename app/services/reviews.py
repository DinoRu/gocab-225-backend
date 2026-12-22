"""Avis clients sur les commandes livrées : note du service, commentaire, réponse du vendeur."""
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BusinessRuleError, NotFoundError
from app.models.sales import SalesClient
from app.models.shop import CatalogueOrder, OrderReview
from app.models.user import User
from app.services.shop import ShopService, serialize_order, serialize_review


def _stars(n: int) -> str:
    return "★" * n + "☆" * (5 - n)


class ReviewService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.shop = ShopService(session)

    # --- client --------------------------------------------------------------

    async def save(self, user: User, order_id: UUID, data: dict) -> dict:
        """Dépose l'avis du client sur une commande livrée (définitif : ni modification ni suppression)."""
        order = await self.shop._load_order(order_id, lock=True)
        if user.client_id is None or order.client_id != user.client_id:
            raise NotFoundError("Commande introuvable.")
        if order.status != "delivered":
            raise BusinessRuleError("Vous pourrez donner votre avis une fois la commande livrée.")
        comment = (data.get("comment") or "").strip() or None
        review = order.review
        first = review is None
        if first:
            review = OrderReview(order_id=order.id, client_id=order.client_id, user_id=user.id, rating=data["rating"])
            self.session.add(review)
        else:
            raise BusinessRuleError("Vous avez déjà donné votre avis sur cette commande : il ne peut plus être modifié.")
        review.rating = data["rating"]
        review.delivery_rating = data.get("delivery_rating")
        review.product_rating = data.get("product_rating")
        review.comment = comment
        # Livrée par l'admin : donner son avis vaut confirmation de réception.
        if not order.received_by_client:
            order.received_by_client = True
            order.client_received_at = func.now()
        if first:
            body = f"Avis du client sur la commande {order.order_number} : {_stars(review.rating)} ({review.rating}/5)"
            if comment:
                body += f"\n« {comment} »"
            await self.shop._post_in_order_thread(order, body, role="client", user=user)
        await self.session.commit()
        return serialize_order(await self.shop._load_order(order_id))

    # --- admin ---------------------------------------------------------------

    async def reply(self, admin: User, order_id: UUID, reply: str) -> dict:
        order = await self.shop._load_order(order_id, lock=True)
        if order.review is None:
            raise NotFoundError("Aucun avis sur cette commande.")
        text = reply.strip()
        if not text:
            raise BusinessRuleError("La réponse est vide.")
        review = order.review
        review.admin_reply = text
        review.replied_at = func.now()
        review.replied_by = admin.id
        await self.shop._post_in_order_thread(
            order, f"Réponse du vendeur à votre avis :\n{text}", role="admin", user=admin,
        )
        await self.session.commit()
        order = await self.shop._load_order(order_id)
        return serialize_review(order.review, order)

    async def list(self, *, rating: int | None, replied: bool | None, search: str | None,
                   page: int, limit: int) -> tuple[list[dict], int]:
        stmt = select(OrderReview).join(CatalogueOrder, CatalogueOrder.id == OrderReview.order_id)
        if rating is not None:
            stmt = stmt.where(OrderReview.rating == rating)
        if replied is not None:
            stmt = stmt.where(OrderReview.admin_reply.is_not(None) if replied else OrderReview.admin_reply.is_(None))
        if search:
            like = f"%{search.strip()}%"
            stmt = stmt.join(SalesClient, SalesClient.id == OrderReview.client_id).where(
                CatalogueOrder.order_number.ilike(like) | SalesClient.name.ilike(like)
                | OrderReview.comment.ilike(like)
            )
        total = await self.session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = list(await self.session.scalars(
            stmt.order_by(OrderReview.created_at.desc()).offset((page - 1) * limit).limit(limit)
        ))
        return [serialize_review(r, r.order) for r in rows], total

    async def summary(self) -> dict:
        """Satisfaction globale : moyennes, répartition des notes, avis sans réponse."""
        avg = lambda col: func.round(func.avg(col), 2)  # noqa: E731
        count, rating, delivery, product = (await self.session.execute(
            select(func.count(), avg(OrderReview.rating), avg(OrderReview.delivery_rating),
                   avg(OrderReview.product_rating))
        )).one()
        dist = dict((await self.session.execute(
            select(OrderReview.rating, func.count()).group_by(OrderReview.rating)
        )).all())
        unanswered = await self.session.scalar(
            select(func.count()).select_from(OrderReview).where(OrderReview.admin_reply.is_(None))
        ) or 0
        unanswered_low = await self.session.scalar(
            select(func.count()).select_from(OrderReview).where(
                OrderReview.admin_reply.is_(None), OrderReview.rating <= 2,
            )
        ) or 0
        delivered = await self.session.scalar(
            select(func.count()).select_from(CatalogueOrder).where(CatalogueOrder.status == "delivered")
        ) or 0
        return {
            "count": count,
            "average": float(rating) if rating is not None else None,
            "delivery_average": float(delivery) if delivery is not None else None,
            "product_average": float(product) if product is not None else None,
            "distribution": {str(n): dist.get(n, 0) for n in range(1, 6)},
            "unanswered": unanswered,
            "unanswered_low": unanswered_low,
            "response_rate": round(count / delivered * 100, 1) if delivered else None,
        }
