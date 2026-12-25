"""Vérifie le compte Orange SMS (jamais les clés affichées).

    python -m scripts.orange_sms                  SMS restants et date d'expiration
    python -m scripts.orange_sms +2250700000000   envoie aussi un code d'essai (1 SMS du forfait)
"""
import asyncio
import sys

import httpx

from app.core.exceptions import AppException
from app.services.otp_senders import OrangeSender, _OrangeRefused
from app.services.phone_auth import normalize_ci_phone


async def main() -> int:
    try:
        sender = OrangeSender()
    except AppException:
        print("ORANGE_SMS_CLIENT_ID et ORANGE_SMS_CLIENT_SECRET manquent dans .env.")
        return 1
    try:
        contracts = await sender.contracts()
    except (_OrangeRefused, httpx.HTTPError) as exc:
        print(f"Compte Orange inaccessible : {exc or type(exc).__name__}")
        return 1
    if not contracts:
        print("Aucun forfait SMS pour la Côte d'Ivoire.")
    for c in contracts:
        print(f"{c.get('offerName')} : {c.get('availableUnits')} SMS, {c.get('status')}, "
              f"jusqu'au {str(c.get('expirationDate'))[:10]}")
    if len(sys.argv) > 1:
        try:
            await sender.send(normalize_ci_phone(sys.argv[1]), "123456", "sms")
        except AppException as exc:  # le détail du refus est dans le journal affiché au-dessus
            print(f"Code d'essai non envoyé : {exc}")
            return 1
        print("Code d'essai accepté par Orange.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
