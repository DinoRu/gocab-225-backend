"""Connexion et inscription des clients par numéro de téléphone et code à usage unique (OTP).

Parcours :
1. ``request_code`` : le client saisit son numéro ; un code à 6 chiffres part par SMS ou WhatsApp.
2. ``verify_code`` : numéro connu → session ouverte ; numéro nouveau → jeton d'inscription
   (valable quelques minutes) qui prouve que le numéro a été vérifié.
3. ``complete_signup`` : nom et profil → fiche client + compte créés, session ouverte.

Protections : code haché (HMAC), validité courte, essais limités par code, envois limités par
numéro (en base, donc commun à tous les processus) et par adresse IP.
"""
import hashlib
import hmac
import re
import secrets
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

from jose import JWTError, jwt
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import AppException, BusinessRuleError
from app.core.security import create_access_token, hash_password
from app.models.phone_otp import PhoneOtp
from app.models.sales import SalesClient
from app.models.user import User
from app.services.otp_senders import get_sender
from app.services.auth import AuthService


CHANNELS = ("sms", "whatsapp")
# Préfixes mobiles ivoiriens (numérotation à 10 chiffres depuis 2021).
OPERATORS = {"07": "Orange", "05": "MTN", "01": "Moov"}
CUSTOMER_KINDS = {"particulier": "Particulier", "mecanicien": "Mécanicien / garage", "revendeur": "Revendeur"}
_SIGNUP_TYP = "phone_signup"


class Forbidden(AppException):
    status_code = 403
    detail = "Accès refusé."


class TooManyRequests(AppException):
    status_code = 429
    detail = "Trop de demandes. Réessayez dans quelques minutes."


def normalize_ci_phone(raw: str) -> str:
    """« 07 58 12 34 56 », « +225 0758123456 »… → « +2250758123456 ». Mobile uniquement."""
    digits = re.sub(r"\D", "", raw or "")
    if digits.startswith("00225"):
        digits = digits[5:]
    elif digits.startswith("225") and len(digits) == 13:
        digits = digits[3:]
    if len(digits) != 10 or digits[:2] not in OPERATORS:
        raise BusinessRuleError("Saisissez un numéro mobile ivoirien à 10 chiffres (07, 05 ou 01).")
    return f"+225{digits}"


def display_phone(phone: str) -> str:
    d = phone[-10:]
    return " ".join(d[i : i + 2] for i in range(0, 10, 2))


def _code_hash(phone: str, code: str) -> str:
    return hmac.new(settings.SECRET_KEY.encode(), f"{phone}:{code}".encode(), hashlib.sha256).hexdigest()


# --- Envoi du code ---------------------------------------------------------------------------


# Fournisseurs : voir app/services/otp_senders.py (Orange ou Infobip en production, console en DEBUG).


# Limite par adresse IP (mémoire du processus, comme l'inscription).
_ip_hits: dict[str, deque] = defaultdict(deque)


def _ip_rate_limit(ip: str | None) -> None:
    if not ip:
        return
    now = time.monotonic()
    hits = _ip_hits[ip]
    while hits and now - hits[0] > 3600:
        hits.popleft()
    if len(hits) >= settings.OTP_MAX_PER_IP_HOUR:
        raise TooManyRequests("Trop de codes demandés depuis cette connexion. Réessayez plus tard.")
    hits.append(now)


class PhoneAuthService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.auth = AuthService(session)

    # 1. Envoi ------------------------------------------------------------------------------
    async def request_code(self, raw_phone: str, channel: str, ip: str | None) -> dict:
        phone = normalize_ci_phone(raw_phone)
        if channel not in CHANNELS:
            raise BusinessRuleError("Canal d'envoi inconnu.")
        now = datetime.now(timezone.utc)

        last = await self.session.scalar(
            select(PhoneOtp).where(PhoneOtp.phone == phone).order_by(PhoneOtp.created_at.desc()).limit(1)
        )
        if last is not None:
            wait = settings.OTP_RESEND_SECONDS - int((now - last.created_at).total_seconds())
            if wait > 0:
                raise TooManyRequests(f"Patientez {wait} s avant de demander un nouveau code.")
        sent_last_hour = await self.session.scalar(
            select(func.count())
            .select_from(PhoneOtp)
            .where(PhoneOtp.phone == phone, PhoneOtp.created_at > now - timedelta(hours=1))
        )
        if (sent_last_hour or 0) >= settings.OTP_MAX_PER_HOUR:
            raise TooManyRequests("Trop de codes envoyés à ce numéro. Réessayez dans une heure.")
        _ip_rate_limit(ip)

        sender = get_sender()
        # Un seul code valable à la fois : les précédents ne marchent plus.
        if last is not None and last.consumed_at is None:
            last.consumed_at = now
        code = f"{secrets.randbelow(1_000_000):06d}"
        self.session.add(
            PhoneOtp(
                phone=phone, code_hash=_code_hash(phone, code), channel=channel, ip=ip,
                expires_at=now + timedelta(seconds=settings.OTP_TTL_SECONDS),
            )
        )
        await self.session.flush()
        # Le code n'est enregistré que si le fournisseur l'a accepté : sinon pas de délai d'attente
        # injustifié, le client peut réessayer tout de suite (ou changer de canal).
        try:
            await sender.send(phone, code, channel)
        except Exception:
            await self.session.rollback()
            raise
        await self.session.commit()

        out = {
            "phone": phone,
            "display_phone": display_phone(phone),
            "operator": OPERATORS[phone[4:6]],
            "channel": channel,
            "expires_in": settings.OTP_TTL_SECONDS,
            "resend_in": settings.OTP_RESEND_SECONDS,
        }
        if sender.name == "console":
            out["debug_code"] = code
        return out

    # 2. Vérification -----------------------------------------------------------------------
    async def verify_code(self, raw_phone: str, code: str) -> dict:
        phone = normalize_ci_phone(raw_phone)
        code = re.sub(r"\D", "", code or "")
        now = datetime.now(timezone.utc)
        otp = await self.session.scalar(
            select(PhoneOtp)
            .where(PhoneOtp.phone == phone, PhoneOtp.consumed_at.is_(None))
            .order_by(PhoneOtp.created_at.desc())
            .limit(1)
            .with_for_update()
        )
        if otp is None or otp.expires_at < now:
            raise BusinessRuleError("Ce code a expiré. Demandez-en un nouveau.")
        if otp.attempts >= settings.OTP_MAX_ATTEMPTS:
            raise TooManyRequests("Trop d'essais avec ce code. Demandez-en un nouveau.")
        if not hmac.compare_digest(otp.code_hash, _code_hash(phone, code)):
            otp.attempts += 1
            left = settings.OTP_MAX_ATTEMPTS - otp.attempts
            await self.session.commit()
            if left <= 0:
                raise TooManyRequests("Code incorrect. Demandez un nouveau code.")
            raise BusinessRuleError(f"Code incorrect. Il vous reste {left} essai{'s' if left > 1 else ''}.")
        otp.consumed_at = now

        user = await self._user_for_phone(phone)
        if user is None:
            await self.session.commit()
            return {
                "status": "profile_required",
                "phone": phone,
                "signup_token": self._signup_token(phone),
            }
        if user.role != "client":
            await self.session.commit()
            raise Forbidden("Ce numéro est lié à un compte de gestion : connectez-vous sur le site.")
        if not user.is_active:
            await self.session.commit()
            raise Forbidden("Ce compte est désactivé. Contactez le service client.")
        user.phone = phone
        user.phone_verified_at = now
        return {"status": "authenticated", **await self._session_for(user)}

    async def _user_for_phone(self, phone: str) -> User | None:
        user = await self.session.scalar(select(User).where(User.phone == phone))
        if user is not None:
            return user
        # Comptes créés avant la connexion par téléphone : retrouvés par le numéro de leur fiche client.
        digits = phone[-10:]
        candidates = (
            await self.session.scalars(
                select(User)
                .join(SalesClient, SalesClient.id == User.client_id)
                .where(
                    User.role == "client",
                    User.phone.is_(None),
                    func.right(func.regexp_replace(SalesClient.phone, r"\D", "", "g"), 10) == digits,
                )
                .order_by(User.created_at.desc())
            )
        ).all()
        return candidates[0] if candidates else None

    def _signup_token(self, phone: str) -> str:
        exp = datetime.now(timezone.utc) + timedelta(minutes=settings.OTP_SIGNUP_MINUTES)
        return jwt.encode({"typ": _SIGNUP_TYP, "phone": phone, "exp": exp}, settings.SECRET_KEY, settings.JWT_ALGORITHM)

    async def _session_for(self, user: User) -> dict:
        access = create_access_token(user_id=user.id, role=user.role)
        refresh = await self.auth._issue_refresh(user.id)
        await self.session.commit()
        return {"access_token": access, "refresh_token": refresh, "token_type": "bearer"}

    # 3. Inscription ------------------------------------------------------------------------
    async def complete_signup(self, signup_token: str, name: str, kind: str) -> dict:
        try:
            payload = jwt.decode(signup_token, settings.SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
        except JWTError as exc:
            raise Forbidden("Vérification expirée. Saisissez à nouveau votre numéro.") from exc
        phone = payload.get("phone")
        if payload.get("typ") != _SIGNUP_TYP or not phone:
            raise Forbidden("Vérification invalide. Saisissez à nouveau votre numéro.")
        if kind not in CUSTOMER_KINDS:
            raise BusinessRuleError("Choisissez votre profil.")
        name = " ".join((name or "").split())
        if not 2 <= len(name) <= 120:
            raise BusinessRuleError("Indiquez votre nom (2 caractères au moins).")

        # Double envoi (réseau lent) : le compte existe déjà, on ouvre simplement la session.
        existing = await self.session.scalar(select(User).where(User.phone == phone))
        if existing is not None:
            return await self._session_for(existing)

        client_name = name
        if await self.session.scalar(select(SalesClient.id).where(SalesClient.name == client_name)):
            client_name = f"{name} ({display_phone(phone)})"
        client = SalesClient(
            name=client_name, contact_name=name, phone=display_phone(phone),
            notes=f"Inscription application (numéro vérifié). Profil : {CUSTOMER_KINDS[kind]}.",
        )
        self.session.add(client)
        await self.session.flush()

        base = f"tel{phone[-10:]}"
        username, n = base, 1
        while await self.auth.users.get_by_username(username) is not None:
            n += 1
            username = f"{base}-{n}"
        user = User(
            username=username, full_name=name, role="client", client_id=client.id, is_active=True,
            # Pas de mot de passe : connexion par code uniquement (empreinte d'un secret jeté).
            password_hash=hash_password(secrets.token_urlsafe(32)),
            phone=phone, phone_verified_at=datetime.now(timezone.utc),
        )
        self.session.add(user)
        await self.session.flush()
        return await self._session_for(user)
