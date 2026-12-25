"""Envoi des codes de connexion (OTP) par SMS ou WhatsApp.

Orange SMS Côte d'Ivoire (production, SMS seulement ; tous les opérateurs ivoiriens) :
- jeton OAuth (Client ID / Client secret) valable 1 h, gardé en mémoire et renouvelé seul ;
- POST {base}/smsmessaging/v1/outbound/tel:+2250000/requests ; expéditeur « Kickas » à faire
  valider par Orange (11 caractères au plus) ; 5 SMS par seconde au plus ;
- forfait SMS prépayé et daté : épuisé ou expiré, plus aucun code ne part (voir OrangeSender.contracts).

Infobip (production) :
- SMS : POST {base}/sms/2/text/advanced, expéditeur alphanumérique (ex. « Kickas ») à faire
  enregistrer par Infobip auprès des opérateurs ivoiriens ;
- WhatsApp : POST {base}/whatsapp/1/message/template, modèle de catégorie « Authentication »
  approuvé par Meta, dont le texte contient le code ({{1}}) et, en général, un bouton « Copier le code ».
Authentification : en-tête ``Authorization: App <clé API>``.

Console : développement (DEBUG) uniquement ; le code est écrit dans les journaux et renvoyé
à l'application, qui l'affiche dans un bandeau « Mode test ».
"""
import asyncio
import logging
import time
from urllib.parse import quote

import httpx

from app.core.config import settings
from app.core.exceptions import AppException, BusinessRuleError

log = logging.getLogger(__name__)


class SendFailed(AppException):
    """Le fournisseur n'a pas accepté le message : rien n'est enregistré, le client peut réessayer."""

    status_code = 502


def otp_message(code: str) -> str:
    minutes = max(1, settings.OTP_TTL_SECONDS // 60)
    return f"{code} est votre code Kickas. Il expire dans {minutes} minutes. Ne le partagez avec personne."


class ConsoleSender:
    name = "console"

    async def send(self, phone: str, code: str, channel: str) -> None:
        log.warning("Code de connexion Kickas pour %s (%s) : %s", phone, channel, code)


class InfobipSender:
    name = "infobip"

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        if not (settings.INFOBIP_BASE_URL and settings.INFOBIP_API_KEY):
            raise BusinessRuleError("L'envoi des codes de connexion n'est pas encore configuré.")
        base = settings.INFOBIP_BASE_URL.strip().rstrip("/")
        self.base = base if base.startswith("http") else f"https://{base}"
        self._transport = transport  # remplaçable dans les tests

    def _payload(self, phone: str, code: str, channel: str) -> tuple[str, dict]:
        to = phone.lstrip("+")
        if channel == "whatsapp":
            if not (settings.INFOBIP_WHATSAPP_SENDER and settings.INFOBIP_WHATSAPP_TEMPLATE):
                raise BusinessRuleError("L'envoi par WhatsApp n'est pas disponible. Choisissez SMS.")
            template_data: dict = {"body": {"placeholders": [code]}}
            if settings.INFOBIP_WHATSAPP_COPY_BUTTON:
                template_data["buttons"] = [{"type": "URL", "parameter": code}]
            return "/whatsapp/1/message/template", {
                "messages": [{
                    "from": settings.INFOBIP_WHATSAPP_SENDER,
                    "to": to,
                    "content": {
                        "templateName": settings.INFOBIP_WHATSAPP_TEMPLATE,
                        "templateData": template_data,
                        "language": settings.INFOBIP_WHATSAPP_LANGUAGE,
                    },
                }]
            }
        return "/sms/2/text/advanced", {
            "messages": [{
                "destinations": [{"to": to}],
                "from": settings.INFOBIP_SMS_SENDER,
                "text": otp_message(code),
                # Un code expiré n'a plus d'intérêt : Infobip abandonne l'envoi après ce délai.
                "validityPeriod": max(1, settings.OTP_TTL_SECONDS // 60),
            }]
        }

    async def send(self, phone: str, code: str, channel: str) -> None:
        path, body = self._payload(phone, code, channel)
        headers = {
            "Authorization": f"App {settings.INFOBIP_API_KEY}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        try:
            async with httpx.AsyncClient(timeout=15, transport=self._transport, trust_env=False) as client:
                r = await client.post(f"{self.base}{path}", json=body, headers=headers)
            data = r.json() if r.content else {}
        except (httpx.HTTPError, ValueError) as exc:
            log.error("Infobip injoignable (%s) : %s", channel, exc)
            raise SendFailed("Le code n'a pas pu être envoyé. Réessayez dans un instant.") from exc

        message = ((data.get("messages") or [{}])[0]) if isinstance(data, dict) else {}
        status = message.get("status") or {}
        group = str(status.get("groupName") or "").upper()
        if r.status_code >= 400 or group in {"REJECTED", "UNDELIVERABLE", "EXPIRED"}:
            # Détail technique dans les journaux, jamais montré au client.
            reason = (
                status.get("description")
                or ((data.get("requestError") or {}).get("serviceException") or {}).get("text")
                if isinstance(data, dict) else None
            )
            log.error("Infobip a refusé l'envoi %s vers %s : HTTP %s, %s", channel, phone[:-4] + "****", r.status_code,
                      reason or group or "sans détail")
            other = "SMS" if channel == "whatsapp" else "WhatsApp"
            raise SendFailed(f"Le code n'a pas pu être envoyé. Réessayez ou choisissez {other}.")
        log.info("Code envoyé par %s (Infobip %s, %s)", channel, message.get("messageId"), group or "PENDING")


class OrangeSender:
    name = "orange"
    BASE = "https://api.orange.com"
    ADDRESS = "tel:+2250000"  # adresse d'envoi fixée par Orange pour la Côte d'Ivoire

    # Jeton partagé entre les requêtes : Orange demande de ne pas en créer un par SMS.
    _token: str | None = None
    _token_until: float = 0.0
    _lock = asyncio.Lock()

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        if not (settings.ORANGE_SMS_CLIENT_ID and settings.ORANGE_SMS_CLIENT_SECRET):
            raise BusinessRuleError("L'envoi des codes de connexion n'est pas encore configuré.")
        self._transport = transport  # remplaçable dans les tests

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=15, transport=self._transport, trust_env=False)

    async def _bearer(self, client: httpx.AsyncClient, refused: str | None = None) -> str:
        """Jeton en cours ; `refused` : jeton qu'Orange vient de refuser, à remplacer."""
        cls = type(self)
        async with cls._lock:
            if cls._token and cls._token != refused and time.monotonic() < cls._token_until:
                return cls._token
            r = await client.post(
                f"{self.BASE}/oauth/v3/token",
                data={"grant_type": "client_credentials"},
                auth=(settings.ORANGE_SMS_CLIENT_ID, settings.ORANGE_SMS_CLIENT_SECRET),
                headers={"Accept": "application/json"},
            )
            if r.status_code >= 400:
                raise _OrangeRefused(r)
            data = r.json()
            cls._token = data["access_token"]
            # Renouvelé une minute avant la fin.
            cls._token_until = time.monotonic() + max(60, int(data.get("expires_in") or 3600) - 60)
            return cls._token

    async def _call(self, client: httpx.AsyncClient, method: str, path: str, **kw) -> httpx.Response:
        token = await self._bearer(client)
        r = await client.request(method, f"{self.BASE}{path}", headers={"Authorization": f"Bearer {token}"}, **kw)
        if r.status_code == 401:  # jeton expiré ou révoqué : un seul nouvel essai
            token = await self._bearer(client, refused=token)
            r = await client.request(method, f"{self.BASE}{path}", headers={"Authorization": f"Bearer {token}"}, **kw)
        if r.status_code >= 400:
            raise _OrangeRefused(r)
        return r

    async def send(self, phone: str, code: str, channel: str) -> None:
        if channel != "sms":
            raise BusinessRuleError("L'envoi par WhatsApp n'est pas disponible. Choisissez SMS.")
        request: dict = {
            "address": f"tel:{phone}",
            "senderAddress": self.ADDRESS,
            "outboundSMSTextMessage": {"message": otp_message(code)},
        }
        # Sans nom : Orange utilise celui créé avec le compte (« SMS 123456 »), utile avant la validation.
        if settings.ORANGE_SMS_SENDER:
            request["senderName"] = settings.ORANGE_SMS_SENDER
        try:
            async with self._client() as client:
                await self._call(
                    client, "POST", f"/smsmessaging/v1/outbound/{quote(self.ADDRESS, safe='')}/requests",
                    json={"outboundSMSMessageRequest": request},
                )
        except _OrangeRefused as exc:
            # Détail technique dans les journaux (forfait épuisé, nom non validé…), jamais montré au client.
            log.error("Orange a refusé l'envoi vers %s : %s", phone[:-4] + "****", exc)
            raise SendFailed("Le code n'a pas pu être envoyé. Réessayez dans un instant.") from exc
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            log.error("Orange injoignable : %s", type(exc).__name__)
            raise SendFailed("Le code n'a pas pu être envoyé. Réessayez dans un instant.") from exc
        log.info("Code envoyé par sms (Orange)")

    async def contracts(self) -> list[dict]:
        """Forfaits SMS du compte pour la Côte d'Ivoire : SMS restants et date d'expiration."""
        async with self._client() as client:
            r = await self._call(client, "GET", "/sms/admin/v1/contracts", params={"country": "CIV"})
            return r.json()


class _OrangeRefused(Exception):
    def __init__(self, r: httpx.Response) -> None:
        try:
            data = r.json()
        except ValueError:
            data = {}
        data = data if isinstance(data, dict) else {}
        err = data.get("requestError") or {}
        detail = err.get("serviceException") or err.get("policyException") or {}
        text = detail.get("text") or data.get("description") or data.get("message") or data.get("error") or "sans détail"
        self.status = r.status_code
        super().__init__(f"HTTP {r.status_code}, {detail.get('messageId') or data.get('code') or ''} {text}".strip())


def get_sender():
    name = (settings.OTP_PROVIDER or "").lower()
    if name == "orange":
        return OrangeSender()
    if name == "infobip":
        return InfobipSender()
    if name == "console" and settings.DEBUG:
        return ConsoleSender()
    raise BusinessRuleError("L'envoi des codes de connexion n'est pas encore configuré.")
