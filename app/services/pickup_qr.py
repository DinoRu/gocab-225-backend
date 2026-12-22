"""QR code de retrait : le client le montre au comptoir, le vendeur le scanne.

Contenu : ``KICKAS-RETRAIT:<n° de commande>:<code de retrait>``. Le serveur envoie la grille du QR
(lignes de « 0 » et « 1 ») : l'application et le site la dessinent sans bibliothèque de QR code.
Le comptoir accepte ce contenu partout où il attend un code (douchette de scan ou caméra).
"""
from __future__ import annotations

from functools import lru_cache

PREFIX = "KICKAS-RETRAIT:"


def payload(order_number: str, code: str) -> str:
    return f"{PREFIX}{order_number}:{code}"


@lru_cache(maxsize=512)
def modules(text: str) -> tuple[str, ...]:
    """Grille du QR (correction M), une chaîne de « 0 »/« 1 » par ligne."""
    from reportlab.graphics.barcode.qr import QrCodeWidget

    widget = QrCodeWidget(text, barLevel="M")
    widget.draw()
    qr = widget.qr
    n = qr.getModuleCount()
    return tuple("".join("1" if qr.isDark(r, c) else "0" for c in range(n)) for r in range(n))


def parse(scanned: str) -> tuple[str | None, str]:
    """Lit un QR scanné ou un code tapé : (n° de commande ou None, code de retrait en majuscules)."""
    text = "".join(scanned.split())
    if text.upper().startswith(PREFIX):
        rest = text[len(PREFIX):]
        number, _, code = rest.rpartition(":")
        return (number or None), code.upper()
    return None, text.upper()
