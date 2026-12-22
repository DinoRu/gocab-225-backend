"""Envoi des codes de connexion (OTP) par SMS ou WhatsApp.

Infobip (production) :
- SMS : POST {base}/sms/2/text/advanced, expéditeur alphanumérique (ex. « Kickas ») à faire
  enregistrer par Infobip auprès des opérateurs ivoiriens ;
- WhatsApp : POST {base}/whatsapp/1/message/template, modèle de catégorie « Authentication »
  approuvé par Meta, dont le texte contient le code ({{1}}) et, en général, un bouton « Copier le code ».
Authentification : en-tête ``Authorization: App <clé API>``.

Console : développement (DEBUG) uniquement ; le code est écrit dans les journaux et renvoyé
à l'application, qui l'affiche dans un bandeau « Mode test ».
"""
import logging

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


def get_sender():
    name = (settings.OTP_PROVIDER or "").lower()
    if name == "infobip":
        return InfobipSender()
    if name == "console" and settings.DEBUG:
        return ConsoleSender()
    raise BusinessRuleError("L'envoi des codes de connexion n'est pas encore configuré.")
