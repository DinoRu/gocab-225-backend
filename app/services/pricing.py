"""Prix pro par quantité (comptes pro validés : garages, flottes…), à la manière d'Alibaba.

Une fiche porte des paliers HT : [{"min_qty": 1, "price": 9000}, {"min_qty": 5, "price": 8500}, …].
Un compte pro paie le prix du palier atteint par la quantité commandée ; les autres clients
paient le prix public (`price`). Un palier n'est jamais plus cher que le prix public.
"""
from decimal import Decimal

from app.core.exceptions import BusinessRuleError
from app.core.tax import vat_amount
from app.models.catalogue import CatalogueItem

MAX_TIERS = 5


def _ttc(ht: Decimal) -> Decimal:
    return Decimal(ht) + vat_amount(Decimal(ht))


def clean_tiers(tiers: list, retail: Decimal | None) -> list[dict]:
    """Valide et normalise les paliers (triés, quantités distinctes, prix décroissants)."""
    out: dict[int, Decimal] = {}
    for t in tiers or []:
        qty = int(t["min_qty"] if isinstance(t, dict) else t.min_qty)
        price = Decimal(str(t["price"] if isinstance(t, dict) else t.price))
        if qty < 1:
            raise BusinessRuleError("Prix pro : la quantité minimale doit être au moins 1.")
        if price <= 0:
            raise BusinessRuleError("Prix pro : le prix doit être supérieur à 0.")
        if retail is not None and price > Decimal(retail):
            raise BusinessRuleError(f"Prix pro dès {qty} : il ne peut pas dépasser le prix public.")
        out[qty] = price
    rows = sorted(out.items())
    if len(rows) > MAX_TIERS:
        raise BusinessRuleError(f"Prix pro : {MAX_TIERS} paliers maximum.")
    for (q1, p1), (q2, p2) in zip(rows, rows[1:]):
        if p2 > p1:
            raise BusinessRuleError(f"Prix pro : le palier dès {q2} doit être moins cher que celui dès {q1}.")
    return [{"min_qty": q, "price": str(p.quantize(Decimal("0.01")))} for q, p in rows]


def tiers(item: CatalogueItem) -> list[tuple[int, Decimal]]:
    return [(int(t["min_qty"]), Decimal(str(t["price"]))) for t in (item.price_tiers or [])]


def unit_price(item: CatalogueItem, quantity: int, pro: bool) -> Decimal | None:
    """Prix unitaire HT payé pour `quantity` pièces."""
    if item.price is None:
        return None
    retail = Decimal(item.price)
    if not pro:
        return retail
    best = retail
    for qty, price in tiers(item):
        if quantity >= qty and price < best:
            best = price
    return best


def next_tier(item: CatalogueItem, quantity: int) -> dict | None:
    """Prochain palier pro (pour inciter : « dès 10 pièces : 8 000 FCFA »)."""
    for qty, price in tiers(item):
        if qty > quantity:
            return {"min_qty": qty, "price": price, "price_ttc": _ttc(price)}
    return None


def serialize_tiers(item: CatalogueItem) -> list[dict]:
    """Paliers affichés (HT et TTC), avec la quantité max de chaque palier."""
    rows = tiers(item)
    out = []
    for i, (qty, price) in enumerate(rows):
        upto = rows[i + 1][0] - 1 if i + 1 < len(rows) else None
        out.append({"min_qty": qty, "max_qty": upto, "price": price, "price_ttc": _ttc(price)})
    return out


def pro_from(item: CatalogueItem) -> Decimal | None:
    """Meilleur prix pro HT (dernier palier), ou None sans paliers."""
    rows = tiers(item)
    return min(p for _, p in rows) if rows else None


def tier_discounts(item: CatalogueItem) -> list[dict]:
    """Paliers sans les prix : remise en % sur le prix public (vitrine pour les non-pros).

    On ne montre pas le prix payé par les garages : leurs clients achètent souvent eux-mêmes
    leurs pièces et verraient la marge du mécanicien.
    """
    if item.price is None or Decimal(item.price) <= 0:
        return []
    retail = Decimal(item.price)
    return [
        {"min_qty": t["min_qty"], "max_qty": t["max_qty"],
         "discount_pct": int(((1 - Decimal(t["price"]) / retail) * 100).to_integral_value(rounding="ROUND_HALF_UP"))}
        for t in serialize_tiers(item)
    ]


def max_discount_pct(item: CatalogueItem) -> int | None:
    rows = tier_discounts(item)
    best = max((r["discount_pct"] for r in rows), default=0)
    return best or None
