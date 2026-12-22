"""Agrégateurs de paiement Mobile Money.

CinetPay (Kickas y accepte Wave et Orange Money en Côte d'Ivoire) :
- initialisation : POST {base}/payment → data.payment_url, où le client choisit son opérateur ;
- vérification : POST {base}/payment/check → data.status (ACCEPTED, REFUSED, WAITING…).
Le statut d'un paiement n'est JAMAIS déduit d'une notification ou d'un retour navigateur :
il est toujours relu auprès de l'agrégateur (vérification serveur à serveur).

Simulation : en développement (DEBUG) uniquement, pour tester le parcours sans clés.
"""
from dataclasses import dataclass
from decimal import Decimal

import httpx

from app.core.config import settings
from app.core.exceptions import BusinessRuleError


@dataclass
class InitResult:
    payment_url: str
    raw: dict | None = None


@dataclass
class CheckResult:
    status: str                  # pending | accepted | refused | cancelled
    amount: Decimal | None = None
    currency: str | None = None
    operator: str | None = None
    operator_reference: str | None = None
    message: str | None = None
    raw: dict | None = None


class CinetPayProvider:
    name = "cinetpay"

    def __init__(self) -> None:
        if not (settings.CINETPAY_API_KEY and settings.CINETPAY_SITE_ID):
            raise BusinessRuleError(
                "Paiement Mobile Money indisponible : l'agrégateur n'est pas configuré."
            )
        self.base = settings.CINETPAY_BASE_URL.rstrip("/")

    def _auth(self) -> dict:
        return {"apikey": settings.CINETPAY_API_KEY, "site_id": settings.CINETPAY_SITE_ID}

    async def init(
        self, *, transaction_id: str, amount: Decimal, description: str,
        notify_url: str, return_url: str, customer: dict, operator: str | None = None,
    ) -> InitResult:
        body = {
            **self._auth(),
            "transaction_id": transaction_id,
            "amount": int(amount),
            "currency": "XOF",
            "description": description[:100],
            "notify_url": notify_url,
            "return_url": return_url,
            "channels": settings.CINETPAY_CHANNELS,
            "lang": "fr",
            **{k: v for k, v in customer.items() if v},
        }
        if operator:
            # Opérateur choisi sur la boutique, retransmis pour suivi : la page de l'agrégateur
            # propose les opérateurs du canal Mobile Money.
            body["metadata"] = f"operator={operator}"
        try:
            async with httpx.AsyncClient(timeout=20) as client:
                r = await client.post(f"{self.base}/payment", json=body)
            data = r.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise BusinessRuleError("Le service de paiement ne répond pas. Réessayez dans un instant.") from exc
        url = (data.get("data") or {}).get("payment_url")
        if str(data.get("code")) != "201" or not url:
            raise BusinessRuleError(
                f"Paiement refusé par l'agrégateur : {data.get('description') or data.get('message') or 'erreur inconnue'}."
            )
        return InitResult(payment_url=url, raw=_safe(data))

    async def check(self, transaction_id: str) -> CheckResult:
        try:
            async with httpx.AsyncClient(timeout=20) as client:
                r = await client.post(
                    f"{self.base}/payment/check", json={**self._auth(), "transaction_id": transaction_id}
                )
            data = r.json()
        except (httpx.HTTPError, ValueError):
            return CheckResult(status="pending", message="Vérification impossible pour le moment.")
        d = data.get("data") or {}
        raw_status = str(d.get("status") or "").upper()
        if str(data.get("code")) == "00" and raw_status == "ACCEPTED":
            status = "accepted"
        elif raw_status in ("REFUSED", "FAILED"):
            status = "refused"
        elif raw_status in ("CANCELED", "CANCELLED"):
            status = "cancelled"
        else:
            status = "pending"  # en attente du client (WAITING_FOR_CUSTOMER…) ou statut inconnu
        amount = d.get("amount")
        return CheckResult(
            status=status,
            amount=Decimal(str(amount)) if amount not in (None, "") else None,
            currency=d.get("currency"),
            operator=d.get("payment_method"),
            operator_reference=d.get("operator_id"),
            message=data.get("message"),
            raw=_safe(data),
        )


class SimulationProvider:
    """Agrégateur factice (DEBUG) : le client est envoyé sur une page du site qui simule le paiement."""
    name = "simulation"

    def __init__(self) -> None:
        if not settings.DEBUG:
            raise BusinessRuleError("Paiement Mobile Money indisponible : l'agrégateur n'est pas configuré.")

    async def init(self, *, transaction_id: str, **_kw) -> InitResult:
        return InitResult(
            payment_url=f"{settings.FRONTEND_URL.rstrip('/')}/boutique/paiement/simulation?tx={transaction_id}"
        )

    async def check(self, transaction_id: str) -> CheckResult | None:
        return None  # le statut est fixé par la page de simulation


def get_provider(name: str | None = None):
    name = (name or settings.PAYMENT_PROVIDER or "").lower()
    if name == "cinetpay":
        return CinetPayProvider()
    if name == "simulation":
        return SimulationProvider()
    raise BusinessRuleError("Paiement Mobile Money indisponible : l'agrégateur n'est pas configuré.")


def _safe(data: dict) -> dict:
    """Réponse brute conservée pour le support, sans les identifiants du marchand."""
    return {k: v for k, v in data.items() if k not in ("apikey", "site_id")}
