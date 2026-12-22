"""Téléchargement sécurisé d'une image depuis un lien en ligne.

Protection SSRF : seuls http/https sont acceptés, l'hôte est résolu puis TOUTES ses
adresses doivent être publiques (pas de localhost, réseau privé, métadonnées cloud…).
La connexion se fait sur l'IP validée (pas de seconde résolution DNS → pas de
« DNS rebinding »), avec le bon Host / SNI pour que TLS vérifie le vrai nom.
Les redirections sont suivies à la main et re-vérifiées à chaque saut.
"""
import asyncio
import ipaddress
import socket
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from app.core.exceptions import BusinessRuleError
from app.services.catalogue_images import MAX_UPLOAD_BYTES

MAX_REDIRECTS = 3
TIMEOUT = httpx.Timeout(10.0, connect=5.0)
USER_AGENT = "Mozilla/5.0 (compatible; CatalogueImageFetcher/1.0)"


def _is_public(ip: ipaddress._BaseAddress) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


async def _resolve_public(host: str, port: int) -> str:
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise BusinessRuleError(f"Hôte introuvable : {host}") from exc
    ips = {ipaddress.ip_address(info[4][0].split("%")[0]) for info in infos}
    if not ips or not all(_is_public(ip) for ip in ips):
        raise BusinessRuleError("Ce lien pointe vers une adresse non autorisée.")
    # Préfère IPv4 (plus souvent joignable depuis un conteneur)
    return str(sorted(ips, key=lambda ip: ip.version)[0])


def _check_url(url: str):
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise BusinessRuleError("Lien invalide : seules les adresses http(s) sont acceptées.")
    if parts.username or parts.password:
        raise BusinessRuleError("Lien invalide : identifiants dans l'URL non acceptés.")
    port = parts.port or (443 if parts.scheme == "https" else 80)
    if port not in (80, 443, 8080, 8443):
        raise BusinessRuleError("Lien invalide : port non autorisé.")
    return parts, port


async def fetch_image(url: str) -> bytes:
    """Télécharge l'image pointée par `url` (10 Mo max). Lève BusinessRuleError si refusé."""
    current = url.strip()
    async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False, trust_env=False) as client:
        for _ in range(MAX_REDIRECTS + 1):
            parts, port = _check_url(current)
            host = parts.hostname
            ip = await _resolve_public(host, port)
            ip_host = f"[{ip}]" if ":" in ip else ip
            pinned = urlunsplit((parts.scheme, f"{ip_host}:{port}", parts.path or "/", parts.query, ""))
            default_port = port == (443 if parts.scheme == "https" else 80)
            headers = {
                "Host": host if default_port else f"{host}:{port}",
                "User-Agent": USER_AGENT,
                "Accept": "image/*",
            }
            try:
                async with client.stream(
                    "GET", pinned, headers=headers, extensions={"sni_hostname": host}
                ) as resp:
                    if resp.status_code in (301, 302, 303, 307, 308):
                        location = resp.headers.get("location")
                        if not location:
                            raise BusinessRuleError("Redirection invalide.")
                        current = urljoin(current, location)
                        continue
                    if resp.status_code != 200:
                        raise BusinessRuleError(f"Lien inaccessible (HTTP {resp.status_code}).")
                    ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
                    if ctype and not (ctype.startswith("image/") or ctype == "application/octet-stream"):
                        raise BusinessRuleError("Ce lien ne pointe pas vers une image.")
                    length = resp.headers.get("content-length")
                    if length and length.isdigit() and int(length) > MAX_UPLOAD_BYTES:
                        raise BusinessRuleError("Image trop volumineuse (10 Mo maximum).")
                    buf = bytearray()
                    async for chunk in resp.aiter_bytes():
                        buf += chunk
                        if len(buf) > MAX_UPLOAD_BYTES:
                            raise BusinessRuleError("Image trop volumineuse (10 Mo maximum).")
                    return bytes(buf)
            except httpx.HTTPError as exc:
                raise BusinessRuleError(f"Impossible de télécharger l'image : {type(exc).__name__}.") from exc
    raise BusinessRuleError("Trop de redirections.")
