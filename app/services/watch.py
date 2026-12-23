"""Favoris et « Prévenez-moi ».

Le stock et les prix changent à plusieurs endroits (admin, commande annulée, retour, import…).
Plutôt que d'ajouter un appel à chacun, une passe régulière compare l'état actuel aux pièces suivies :
aucun changement ne peut être oublié, et plusieurs pièces d'un même client font une seule notification.
"""
import asyncio
import logging
from collections import defaultdict
from decimal import Decimal
from uuid import UUID

from sqlalchemy import delete, func, select, union_all, literal
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BusinessRuleError, NotFoundError
from app.models.catalogue import CatalogueItem
from app.models.notification import Notification
from app.models.user import User
from app.models.watch import Favorite, StockAlert
from app.services import push
from app.services.catalogue import CatalogueService
from app.services.shop import ShopService, _ttc, serialize_product

log = logging.getLogger(__name__)

EVERY_SECONDS = 60
# En dessous, la baisse ne mérite pas de déranger ; plusieurs petites baisses s'additionnent.
MIN_DROP = Decimal("0.03")
FAVORITES_ROUTE = "/boutique/favoris"


def product_route(item_id) -> str:
    return f"/boutique/produits/{item_id}"


def _fcfa(ht) -> str:
    return f"{int(_ttc(ht)):,}".replace(",", " ") + " FCFA"


class WatchService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def watched(self, user: User) -> dict:
        """Identifiants suivis : l'application allume les cœurs sans interroger chaque pièce."""
        async def ids(model):
            return list((await self.session.scalars(select(model.item_id).where(model.user_id == user.id))).all())
        return {"favorites": await ids(Favorite), "stock_alerts": await ids(StockAlert)}

    async def list_favorites(self, user: User, *, page: int, limit: int) -> tuple[list[dict], int]:
        where = (Favorite.user_id == user.id, CatalogueItem.is_published.is_(True))
        total = await self.session.scalar(
            select(func.count()).select_from(Favorite).join(CatalogueItem, CatalogueItem.id == Favorite.item_id)
            .where(*where)) or 0
        rows = await self.session.scalars(
            CatalogueService(self.session)._eager(select(CatalogueItem))
            .join(Favorite, Favorite.item_id == CatalogueItem.id).where(*where)
            .order_by(Favorite.created_at.desc(), CatalogueItem.id)
            .offset((page - 1) * limit).limit(limit))
        pro = await ShopService(self.session).is_pro(user)
        return [serialize_product(i, pro=pro) for i in rows], total

    async def _item(self, item_id: UUID) -> CatalogueItem:
        item = await self.session.get(CatalogueItem, item_id)
        if item is None or not item.is_published:
            raise NotFoundError("Produit introuvable.")
        return item

    async def add_favorite(self, user: User, item_id: UUID) -> None:
        item = await self._item(item_id)
        await self.session.execute(
            insert(Favorite).values(user_id=user.id, item_id=item_id, ref_price=item.price).on_conflict_do_nothing())
        await self.session.commit()

    async def add_stock_alert(self, user: User, item_id: UUID) -> None:
        item = await self._item(item_id)
        if item.stock_quantity > 0:
            raise BusinessRuleError("Bonne nouvelle : cette pièce est déjà en stock.")
        await self.session.execute(
            insert(StockAlert).values(user_id=user.id, item_id=item_id).on_conflict_do_nothing())
        await self.session.commit()

    async def remove(self, model, user: User, item_id: UUID) -> None:
        await self.session.execute(delete(model).where(model.user_id == user.id, model.item_id == item_id))
        await self.session.commit()

    async def demand(self, limit: int = 50) -> list[dict]:
        """Vendeur : pièces que les clients attendent, à réapprovisionner en premier."""
        both = union_all(
            select(StockAlert.item_id, literal(1).label("waiting"), literal(0).label("favorite")),
            select(Favorite.item_id, literal(0), literal(1)),
        ).subquery()
        waiting, favorites = func.sum(both.c.waiting), func.sum(both.c.favorite)
        rows = await self.session.execute(
            select(CatalogueItem.id, CatalogueItem.reference, CatalogueItem.designation,
                   CatalogueItem.stock_quantity, waiting, favorites)
            .join(both, both.c.item_id == CatalogueItem.id).group_by(CatalogueItem.id)
            .order_by(waiting.desc(), favorites.desc(), CatalogueItem.designation).limit(limit))
        return [{"item_id": i, "reference": r, "designation": d, "stock_quantity": s, "waiting": w, "favorites": f}
                for i, r, d, s, w, f in rows]

    # --- alertes -------------------------------------------------------------

    async def _restocked(self) -> dict[UUID, list[CatalogueItem]]:
        rows = (await self.session.execute(
            select(StockAlert, CatalogueItem).join(CatalogueItem, CatalogueItem.id == StockAlert.item_id)
            .where(CatalogueItem.stock_quantity > 0, CatalogueItem.is_published.is_(True))
            .order_by(StockAlert.created_at).with_for_update(of=StockAlert, skip_locked=True))).all()
        out = defaultdict(list)
        for alert, item in rows:
            out[alert.user_id].append(item)
            await self.session.delete(alert)
        return out

    async def _cheaper(self) -> dict[UUID, list[tuple[CatalogueItem, Decimal]]]:
        rows = (await self.session.execute(
            select(Favorite, CatalogueItem).join(CatalogueItem, CatalogueItem.id == Favorite.item_id)
            .where(CatalogueItem.is_published.is_(True), CatalogueItem.price.is_not(None),
                   (Favorite.ref_price.is_(None)) | (CatalogueItem.price <= Favorite.ref_price * (1 - MIN_DROP)))
            .order_by(Favorite.created_at).with_for_update(of=Favorite, skip_locked=True))).all()
        out = defaultdict(list)
        for fav, item in rows:
            if fav.ref_price is not None:      # sinon : pièce sans prix à l'ajout, premier prix connu
                out[fav.user_id].append((item, fav.ref_price))
            fav.ref_price = item.price
        return out

    async def sweep(self) -> int:
        """Prévient les clients concernés ; renvoie le nombre de notifications."""
        notes: list[Notification] = []

        def add(user_id, kind, title, body, items):
            route = product_route(items[0].id) if len(items) == 1 else FAVORITES_ROUTE
            data = {"type": kind, "route": route}
            if len(items) == 1:
                data["item_id"] = str(items[0].id)
            notes.append(Notification(user_id=user_id, type=kind, title=title, body=body, route=route, data=data))

        for user_id, items in (await self._restocked()).items():
            # Une notification par pièce : le client a demandé chacune, et doit pouvoir l'ouvrir.
            for item in items:
                add(user_id, "restock", "De nouveau en stock",
                    f"{item.designation} est disponible. Commandez avant la prochaine rupture.", [item])
        for user_id, drops in (await self._cheaper()).items():
            items = [i for i, _ in drops]
            if len(drops) == 1:
                item, old = drops[0]
                add(user_id, "price_drop", "Baisse de prix",
                    f"{item.designation} : {_fcfa(item.price)} au lieu de {_fcfa(old)}.", items)
            else:
                add(user_id, "price_drop", "Vos favoris baissent de prix",
                    f"{len(items)} pièces, dont {items[0].designation} à {_fcfa(items[0].price)}.", items)
        self.session.add_all(notes)
        await self.session.commit()
        # Téléphones prévenus après l'enregistrement : un échec d'envoi ne renvoie jamais l'alerte deux fois.
        for n in notes:
            tokens = await push.tokens_for_users(self.session, [n.user_id])
            await push.send_to_tokens(tokens, title=n.title, body=n.body, data=n.data)
        return len(notes)


async def watch_loop() -> None:
    from app.database.session import async_session_factory
    while True:
        await asyncio.sleep(EVERY_SECONDS)
        try:
            async with async_session_factory() as session:
                if sent := await WatchService(session).sweep():
                    log.info("Pièces suivies : %d notification(s)", sent)
        except Exception:  # noqa: BLE001 — la boucle ne doit jamais s'arrêter
            log.exception("Pièces suivies : erreur")
