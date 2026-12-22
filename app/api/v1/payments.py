"""Paiement des commandes (Mobile Money via agrégateur, espèces) et points de retrait."""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse

from app.api.auth_deps import AdminOnly, ClientUser
from app.api.deps import SessionDep
from app.core.config import settings
from app.schemas.shop import (
    PaymentRequest, PickupHandover,
    CashPayment, OrderAdminRead, OrderRead, PaymentSimulation, PaymentStart, PickupPointInput,
    PickupPointRead, SimulationInfo,
)
from app.services.payments import PaymentService
from app.services.pickup_points import PickupPointService


def _payments(session: SessionDep) -> PaymentService:
    return PaymentService(session)


def _points(session: SessionDep) -> PickupPointService:
    return PickupPointService(session)


Payments = Annotated[PaymentService, Depends(_payments)]
Points = Annotated[PickupPointService, Depends(_points)]

# --- Client -------------------------------------------------------------------
router = APIRouter(prefix="/shop", tags=["boutique — paiement"])


@router.get("/pickup-points", response_model=list[PickupPointRead])
async def list_pickup_points(points: Points):
    """Points de retrait ouverts (public : affichés sur la carte de la boutique)."""
    return await points.list(active_only=True)


@router.post("/orders/{order_id}/pay", response_model=PaymentStart)
async def pay_order(order_id: UUID, payments: Payments, user: ClientUser, payload: PaymentRequest | None = None):
    """Démarre un paiement Mobile Money avec l'opérateur choisi : renvoie l'URL de la page de paiement."""
    return await payments.start_mobile_money(
        user, order_id, operator=payload.operator if payload else None, app=bool(payload and payload.app),
    )


@router.post("/orders/{order_id}/payment/refresh", response_model=OrderRead)
async def refresh_my_payment(order_id: UUID, payments: Payments, user: ClientUser):
    """Relit le statut du paiement auprès de l'agrégateur (au retour de la page de paiement)."""
    return await payments.refresh(order_id, user=user)


@router.get("/payments/{transaction_id}/simulation", response_model=SimulationInfo)
async def simulation_info(transaction_id: str, payments: Payments, user: ClientUser):
    return await payments.simulation_info(user, transaction_id)


@router.post("/payments/{transaction_id}/simulate", response_model=OrderRead)
async def simulate_payment(transaction_id: str, payload: PaymentSimulation, payments: Payments, user: ClientUser):
    """Développement uniquement (DEBUG) : simule l'issue d'un paiement Mobile Money."""
    return await payments.simulate(user, transaction_id, payload.outcome)


# --- Agrégateur (sans authentification : le statut est toujours revérifié) ------
public_router = APIRouter(prefix="/payments", tags=["paiement — agrégateur"])


@public_router.post("/cinetpay/notify", response_class=PlainTextResponse)
async def cinetpay_notify(request: Request, payments: Payments):
    """Notification CinetPay : on ne lit que l'identifiant de transaction, puis on revérifie
    le statut auprès de CinetPay (aucune donnée de la notification n'est crue telle quelle)."""
    try:
        form = await request.form()
        tx = form.get("cpm_trans_id") or form.get("transaction_id")
    except Exception:  # corps non « form » : JSON éventuel
        tx = None
    if not tx:
        try:
            tx = (await request.json()).get("cpm_trans_id")
        except Exception:
            tx = None
    if tx:
        await payments.notify(str(tx)[:64])
    return "OK"


_APP_RETURN_PAGE = """<!doctype html>
<html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Paiement terminé · Kickas</title>
<style>
body{margin:0;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;background:#F5F4FA;color:#17123A;
display:flex;min-height:100vh;align-items:center;justify-content:center;padding:24px;box-sizing:border-box}
.card{background:#fff;border-radius:24px;padding:32px 24px;max-width:380px;text-align:center}
.ok{width:64px;height:64px;border-radius:50%;background:#DCFCE7;color:#16A34A;font-size:34px;line-height:64px;margin:0 auto 16px}
h1{font-size:22px;margin:0 0 8px}p{color:#6B6590;line-height:1.45;margin:0 0 22px}
a{display:block;background:#F97316;color:#fff;text-decoration:none;font-weight:700;padding:15px;border-radius:14px}
</style></head><body><div class="card"><div class="ok">✓</div>
<h1>Paiement terminé</h1>
<p>Revenez dans l'application Kickas : votre commande se met à jour automatiquement.</p>
<a href="__LINK__">Revenir dans Kickas</a></div></body></html>"""


@public_router.api_route("/return/{order_id}", methods=["GET", "POST"], include_in_schema=False)
async def payment_return(order_id: UUID, app: bool = False):
    """Retour du client depuis la page de paiement → page de sa commande (qui relit le statut).
    Depuis l'application : page « revenez dans Kickas » (le navigateur n'a pas la session du client)."""
    if app:
        link = f"{settings.FRONTEND_URL.rstrip('/')}/boutique/commandes/{order_id}"
        return HTMLResponse(_APP_RETURN_PAGE.replace("__LINK__", link))
    return RedirectResponse(
        f"{settings.FRONTEND_URL.rstrip('/')}/boutique/commandes/{order_id}?paiement=retour",
        status_code=status.HTTP_303_SEE_OTHER,
    )


# --- Vendeur --------------------------------------------------------------------
admin_router = APIRouter(tags=["paiement — admin"])


@admin_router.post("/catalogue-orders/{order_id}/cash-payment", response_model=OrderAdminRead)
async def record_cash_payment(order_id: UUID, payload: CashPayment, payments: Payments, user: AdminOnly):
    """Encaissement en espèces (au point de retrait ou à la livraison)."""
    return await payments.record_cash(user, order_id, payload.note)


@admin_router.post("/catalogue-orders/{order_id}/payment/refresh", response_model=OrderAdminRead)
async def admin_refresh_payment(order_id: UUID, payments: Payments, _user: AdminOnly):
    return await payments.refresh(order_id, admin=True)


@admin_router.get("/pickup-points", response_model=list[PickupPointRead])
async def admin_list_pickup_points(points: Points, _user: AdminOnly):
    return await points.list(active_only=False)


@admin_router.post("/pickup-points", response_model=PickupPointRead, status_code=status.HTTP_201_CREATED)
async def create_pickup_point(payload: PickupPointInput, points: Points, _user: AdminOnly):
    return await points.save(payload.model_dump())


@admin_router.put("/pickup-points/{point_id}", response_model=PickupPointRead)
async def update_pickup_point(point_id: UUID, payload: PickupPointInput, points: Points, _user: AdminOnly):
    return await points.save(payload.model_dump(), point_id)


@admin_router.delete("/pickup-points/{point_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_pickup_point(point_id: UUID, points: Points, _user: AdminOnly):
    """Supprime un point jamais utilisé ; sinon le désactive (historique des commandes conservé)."""
    await points.delete(point_id)


@admin_router.post("/catalogue-orders/{order_id}/handover", response_model=OrderAdminRead)
async def handover_order(order_id: UUID, payload: PickupHandover, session: SessionDep, user: AdminOnly):
    """Remise au comptoir : contrôle du code de retrait, encaissement des espèces si besoin."""
    from app.services.pickup_flow import PickupFlowService
    return await PickupFlowService(session).handover(user, order_id, payload.code, payload.note)
