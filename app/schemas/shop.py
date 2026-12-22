import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.catalogue import CrossReferenceRead, FitmentRead, PhotoRead, SpecItem

OrderStatus = Literal["offered", "pending", "confirmed", "shipped", "ready", "delivered", "cancelled"]


# --- Produits (vue client du catalogue) -------------------------------------

class MatchedReference(BaseModel):
    """Référence d'origine ou équivalente qui a fait trouver la pièce (recherche par n° de pièce)."""
    brand: str
    reference: str
    kind: str   # oem | equivalent | aftermarket


class ProductSummary(BaseModel):
    id: uuid.UUID
    reference: str
    designation: str
    manufacturer: str | None
    category: str | None
    brands: list[str]
    is_universal: bool
    thumbnail_url: str | None
    price: Decimal | None              # HT
    price_ttc: Decimal | None
    stock_quantity: int
    delivery_days: int | None
    orderable: bool
    rating_avg: Decimal | None = None   # note moyenne des avis visibles
    rating_count: int = 0
    condition: str = "new"              # new | used | refurbished
    condition_grade: str | None = None  # A | B | C (occasion)
    warranty_days: int | None = None
    pro_price_from_ttc: Decimal | None = None    # meilleur prix pro (incitation « dès … »)
    price_tiers: list["TierRead"] | None = None  # comptes pro uniquement
    pro_discounts: list["TierDiscount"] = []     # paliers en % (visibles de tous, sans prix)
    pro_max_discount_pct: int | None = None
    viewer_is_pro: bool = False
    matched_reference: MatchedReference | None = None


class TierDiscount(BaseModel):
    min_qty: int
    max_qty: int | None
    discount_pct: int


class TierRead(BaseModel):
    min_qty: int
    max_qty: int | None
    price: Decimal
    price_ttc: Decimal


class ProductDetail(ProductSummary):
    condition_notes: str | None = None
    description: str | None
    specs: list[SpecItem]
    fitments: list[FitmentRead]
    cross_references: list[CrossReferenceRead]
    photos: list[PhotoRead]


# --- Panier ----------------------------------------------------------------

class CartAdd(BaseModel):
    item_id: uuid.UUID
    quantity: int = Field(default=1, gt=0, le=10_000)


class CartSet(BaseModel):
    quantity: int = Field(ge=0, le=10_000, description="0 = retirer du panier")


class CartLines(BaseModel):
    """Panier d'un visiteur sans compte (gardé sur son appareil)."""
    lines: list[CartAdd] = Field(max_length=100)

    def quantities(self) -> dict[uuid.UUID, int]:
        out: dict[uuid.UUID, int] = {}
        for line in self.lines:
            out[line.item_id] = out.get(line.item_id, 0) + line.quantity
        return out


class CartLine(BaseModel):
    item_id: uuid.UUID
    reference: str
    designation: str
    thumbnail_url: str | None
    unit_price: Decimal | None
    quantity: int
    line_total: Decimal | None
    stock_quantity: int
    delivery_days: int | None
    available: bool
    issue: str | None                  # ex. « Produit retiré de la vente »
    backorder_quantity: int = 0        # pré-commande : pièces au-delà du stock, commandées au fournisseur
    list_unit_price: Decimal | None = None   # prix public HT quand un prix pro s'applique
    unit_price_ttc: Decimal | None = None
    line_total_ttc: Decimal | None = None
    list_unit_price_ttc: Decimal | None = None
    next_tier: dict | None = None            # prochain palier pro : {min_qty, price, price_ttc}
    condition: str = "new"
    condition_grade: str | None = None


class CartRead(BaseModel):
    is_pro: bool = False
    pro_savings_ttc: Decimal = Decimal("0")
    lines: list[CartLine]
    item_count: int
    total_ht: Decimal
    vat: Decimal
    total_ttc: Decimal
    estimated_delivery_days: int | None
    can_checkout: bool
    has_preorder: bool = False


Fulfillment = Literal["delivery", "pickup"]
PaymentMethod = Literal["mobile_money", "cash"]
PaymentOperator = Literal["wave", "orange"]


class FulfillmentChoice(BaseModel):
    fulfillment: Fulfillment = "delivery"
    pickup_point_id: uuid.UUID | None = Field(default=None, description="Obligatoire pour un retrait")
    payment_method: PaymentMethod = Field(
        default="mobile_money", description="Espèces : au retrait (si le point les accepte) ou au livreur à la livraison"
    )
    payment_operator: PaymentOperator | None = Field(
        default=None, description="Opérateur Mobile Money choisi (Wave ou Orange Money)"
    )
    address_id: uuid.UUID | None = Field(
        default=None, description="Adresse de livraison (défaut : l'adresse par défaut du client)"
    )


class Checkout(FulfillmentChoice):
    notes: str | None = Field(default=None, max_length=2000, description="Message pour le vendeur")


class CartCheckout(Checkout):
    """Validation du panier : tout le panier, ou seulement les articles cochés."""
    item_ids: list[uuid.UUID] | None = Field(
        default=None, min_length=1, max_length=200,
        description="Articles du panier à commander (cochés) ; absent = tout le panier. Les autres y restent.",
    )


class BuyNow(Checkout):
    """Achat immédiat d'une pièce, sans passer par le panier (qui reste inchangé)."""
    item_id: uuid.UUID
    quantity: int = Field(default=1, gt=0, le=10_000)


# --- Commandes -------------------------------------------------------------

class OrderLine(BaseModel):
    id: uuid.UUID
    item_id: uuid.UUID | None
    reference: str
    designation: str
    quantity: int
    unit_price: Decimal
    line_total: Decimal
    delivery_days: int | None
    backorder_quantity: int = 0                # pré-commande : à commander chez le fournisseur
    list_unit_price: Decimal | None = None     # prix HT avant remise (négociée ou prix pro)
    unit_price_ttc: Decimal | None = None
    line_total_ttc: Decimal | None = None
    purchase_price: Decimal | None = None      # admin uniquement
    condition: str | None = None
    condition_grade: str | None = None
    warranty_days: int | None = None
    thumbnail_url: str | None = None


class ClientRef(BaseModel):
    id: uuid.UUID
    name: str


class ReviewInput(BaseModel):
    rating: int = Field(ge=1, le=5, description="Note globale du service")
    delivery_rating: int | None = Field(default=None, ge=1, le=5, description="Livraison / retrait")
    product_rating: int | None = Field(default=None, ge=1, le=5, description="Pièces conformes")
    comment: str | None = Field(default=None, max_length=2000)


class ReviewReply(BaseModel):
    reply: str = Field(min_length=1, max_length=2000)


class ReviewRead(BaseModel):
    id: uuid.UUID
    order_id: uuid.UUID
    order_number: str
    client: ClientRef
    fulfillment: str
    rating: int
    delivery_rating: int | None
    product_rating: int | None
    comment: str | None
    admin_reply: str | None
    replied_at: datetime | None
    created_at: datetime
    updated_at: datetime
    editable: bool


class ReviewSummary(BaseModel):
    count: int
    average: float | None
    delivery_average: float | None
    product_average: float | None
    distribution: dict[str, int]
    unanswered: int
    unanswered_low: int
    response_rate: float | None



class PickupQr(BaseModel):
    """QR code de retrait, à dessiner tel quel (une chaîne de « 0 »/« 1 » par ligne)."""
    payload: str
    modules: list[str]

class OrderRead(BaseModel):
    id: uuid.UUID
    order_number: str
    status: OrderStatus
    order_date: date
    estimated_delivery_date: date | None
    client: ClientRef
    placed_by: str | None
    notes: str | None
    carrier: str | None
    tracking_number: str | None
    shipped_at: datetime | None
    delivered_at: datetime | None
    received_by_client: bool
    client_received_at: datetime | None = None
    review: ReviewRead | None = None
    can_review: bool = False
    delivery_address: str | None = None
    delivery_phone: str | None = None
    is_preorder: bool = False          # au moins une pièce commandée au fournisseur
    lines: list[OrderLine]
    total_ht: Decimal
    vat: Decimal
    total_ttc: Decimal
    discount: Decimal = Decimal("0")           # remise négociée (TTC si TVA)
    invoice_number: str
    invoice_revision: int = 0
    pro_pricing: bool = False
    invoice_revised_at: datetime | None = None
    vat_applicable: bool
    courier_name: str | None = None
    courier_phone: str | None = None
    courier_vehicle: str | None = None
    fulfillment: str = "delivery"
    pickup_point: "PickupPointRead | None" = None
    payment_method: str | None = None
    payment_operator: str | None = None
    payment_due_at: datetime | None = None
    pickup_code: str | None = None             # client uniquement
    pickup_qr: PickupQr | None = None          # client uniquement : QR code du retrait
    ready_at: datetime | None = None
    pickup_deadline: datetime | None = None
    payment_status: str = "unpaid"
    paid_at: datetime | None = None
    paid_amount: Decimal | None = None
    payments: list["PaymentRead"] = []
    created_at: datetime
    updated_at: datetime


class OrderAdminRead(OrderRead):
    admin_notes: str | None
    converted_sale_id: uuid.UUID | None


class DiscountLine(BaseModel):
    line_id: uuid.UUID
    # Prix unitaire accordé, tel que le voit le client : TTC si la commande est soumise à la TVA.
    unit_price: Decimal = Field(gt=0, max_digits=12, decimal_places=2)


class OrderDiscount(BaseModel):
    lines: list[DiscountLine] = Field(min_length=1)
    message: str | None = Field(default=None, max_length=2000)


class OfferLine(BaseModel):
    item_id: uuid.UUID
    quantity: int = Field(gt=0, le=10000)
    unit_price: Decimal = Field(gt=0, max_digits=12, decimal_places=2, description="Prix accordé TTC")


class OfferCreate(BaseModel):
    """Offre de prix envoyée par le vendeur dans une discussion générale."""
    conversation_id: uuid.UUID
    lines: list[OfferLine] = Field(min_length=1, max_length=50)
    message: str | None = Field(default=None, max_length=2000)


class OfferAccept(FulfillmentChoice):
    pass


class PickupPointInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    city: str | None = Field(default="Abidjan", max_length=80)
    area: str | None = Field(default=None, max_length=120)
    address: str | None = Field(default=None, max_length=2000)
    phone: str | None = Field(default=None, max_length=30)
    opening_hours: str | None = Field(default=None, max_length=200)
    latitude: Decimal = Field(ge=-90, le=90, max_digits=9, decimal_places=6)
    longitude: Decimal = Field(ge=-180, le=180, max_digits=9, decimal_places=6)
    accepts_cash: bool = True
    is_active: bool = True


class PickupPointRead(BaseModel):
    id: uuid.UUID
    name: str
    city: str
    area: str | None
    address: str | None
    phone: str | None
    opening_hours: str | None
    latitude: float
    longitude: float
    accepts_cash: bool
    is_active: bool
    order_count: int | None = None


class PaymentRead(BaseModel):
    id: uuid.UUID
    provider: str
    transaction_id: str
    amount: Decimal
    currency: str
    status: str
    operator: str | None
    operator_reference: str | None
    message: str | None = None
    created_at: datetime
    updated_at: datetime


class PaymentRequest(BaseModel):
    operator: PaymentOperator | None = Field(default=None, description="Opérateur choisi (sinon celui de la commande)")
    app: bool = Field(
        default=False,
        description="Paiement lancé depuis l'application mobile : le retour affiche « revenez dans l'application » "
        "au lieu de la page web de la commande (qui demanderait de se connecter dans le navigateur).",
    )


class PaymentStart(BaseModel):
    payment_url: str
    transaction_id: str
    amount: Decimal


class CashPayment(BaseModel):
    note: str | None = Field(default=None, max_length=300)


class PaymentSimulation(BaseModel):
    outcome: Literal["success", "failure", "cancel"]


class SimulationInfo(BaseModel):
    transaction_id: str
    amount: Decimal
    status: str
    order_id: uuid.UUID
    order_number: str
    operator: str | None = None


class OrderStatusChange(BaseModel):
    status: Literal["confirmed", "shipped", "ready", "delivered", "cancelled"]
    admin_notes: str | None = Field(default=None, max_length=2000)
    estimated_delivery_date: date | None = None
    # Expédition : infos du livreur (obligatoires) ; le n° de suivi est généré par le serveur.
    carrier: str | None = Field(default=None, max_length=100, description="Société / service de livraison")
    courier_name: str | None = Field(default=None, max_length=120)
    courier_phone: str | None = Field(default=None, max_length=30)
    courier_vehicle: str | None = Field(default=None, max_length=60)


class ShippingUpdate(BaseModel):
    """Correction des infos du livreur (le n° de suivi généré ne se modifie pas)."""
    carrier: str | None = Field(default=None, max_length=100)
    courier_name: str = Field(min_length=2, max_length=120)
    courier_phone: str = Field(min_length=6, max_length=30)
    courier_vehicle: str | None = Field(default=None, max_length=60)


class OrderConvert(BaseModel):
    vat_applicable: bool | None = None   # défaut : celui de la commande


OrderRead.model_rebuild()
OrderAdminRead.model_rebuild()


# --- Avis produits (achats vérifiés) ------------------------------------------

class ProductReviewInput(BaseModel):
    rating: int = Field(ge=1, le=5)
    title: str | None = Field(default=None, max_length=120)
    comment: str | None = Field(default=None, max_length=3000)
    vehicle: str | None = Field(default=None, max_length=120)


class ProductReviewItemRef(BaseModel):
    id: uuid.UUID
    reference: str
    designation: str


class ProductReviewRead(BaseModel):
    id: uuid.UUID
    item_id: uuid.UUID
    rating: int
    title: str | None
    comment: str | None
    vehicle: str | None
    author: str
    verified: bool
    admin_reply: str | None
    replied_at: datetime | None
    created_at: datetime
    updated_at: datetime
    mine: bool = False
    is_hidden: bool | None = None
    # admin uniquement
    client: ClientRef | None = None
    item: ProductReviewItemRef | None = None
    order_number: str | None = None
    order_id: uuid.UUID | None = None


class ProductRatingSummary(BaseModel):
    count: int
    average: float | None
    distribution: dict[str, int]


class ProductReviewsPage(BaseModel):
    summary: ProductRatingSummary
    items: list[ProductReviewRead]
    total: int
    page: int
    limit: int
    pages: int
    my_review: ProductReviewRead | None
    can_review: bool


class OrderProductReview(BaseModel):
    item_id: uuid.UUID
    reference: str
    designation: str
    can_review: bool
    review: ProductReviewRead | None


class ProductReviewAdminSummary(BaseModel):
    count: int
    average: float | None
    hidden: int
    unanswered_low: int
    products_rated: int


class ProductReviewReply(BaseModel):
    reply: str | None = Field(default=None, max_length=2000)


class ProductReviewVisibility(BaseModel):
    hidden: bool


class PickupHandover(BaseModel):
    code: str = Field(
        min_length=4, max_length=80,
        description="Code de retrait présenté par le client, ou contenu de son QR code scanné",
    )
    note: str | None = Field(default=None, max_length=300)
