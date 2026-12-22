from typing import Annotated

import time
from collections import defaultdict, deque

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordRequestForm

from app.api.deps import SessionDep
from app.api.auth_deps import CurrentUserDep
from app.schemas.auth import (
    CurrentUser, OtpRequestInput, OtpRequestOut, OtpVerifyInput, OtpVerifyOut, PhoneSignupInput,
    RefreshInput, RegisterInput, Token,
)
from app.services.auth import AuthService
from app.services.phone_auth import PhoneAuthService

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=Token)
async def login(
    session: SessionDep,
    form: Annotated[OAuth2PasswordRequestForm, Depends()],
):
    access, refresh = await AuthService(session).authenticate(form.username, form.password)
    return {"access_token": access, "refresh_token": refresh, "token_type": "bearer"}


@router.post("/refresh", response_model=Token)
async def refresh(session: SessionDep, payload: RefreshInput):
    access, new_refresh = await AuthService(session).refresh(payload.refresh_token)
    return {"access_token": access, "refresh_token": new_refresh, "token_type": "bearer"}


@router.post("/logout", status_code=204)
async def logout(session: SessionDep, payload: RefreshInput):
    await AuthService(session).logout(payload.refresh_token)


@router.get("/me", response_model=CurrentUser)
async def me(user: CurrentUserDep):
    """Retourne l'utilisateur connecté (utile au frontend au démarrage)."""
    return user

# Limite simple (mémoire du processus) : 5 inscriptions / 15 min par adresse IP.
_REGISTER_WINDOW = 15 * 60
_REGISTER_MAX = 5
_register_hits: dict[str, deque] = defaultdict(deque)


def _register_rate_limit(request: Request) -> None:
    ip = request.headers.get("x-forwarded-for", "").split(",")[0].strip() or (
        request.client.host if request.client else "?"
    )
    now = time.monotonic()
    hits = _register_hits[ip]
    while hits and now - hits[0] > _REGISTER_WINDOW:
        hits.popleft()
    if len(hits) >= _REGISTER_MAX:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Trop de tentatives d'inscription. Réessayez dans quelques minutes.",
        )
    hits.append(now)


@router.post("/register", response_model=Token, status_code=status.HTTP_201_CREATED)
async def register(session: SessionDep, payload: RegisterInput, request: Request):
    """Inscription publique d'un client : crée sa fiche client et son compte (actif),
    puis renvoie les jetons de session."""
    _register_rate_limit(request)
    access, refresh_token = await AuthService(session).register_client(
        name=payload.name, phone=payload.phone, email=payload.email,
        username=payload.username, password=payload.password,
    )
    return {"access_token": access, "refresh_token": refresh_token, "token_type": "bearer"}


# --- Connexion / inscription par téléphone (application mobile) ---------------------------


def _client_ip(request: Request) -> str | None:
    return request.headers.get("x-forwarded-for", "").split(",")[0].strip() or (
        request.client.host if request.client else None
    )


@router.post("/otp/request", response_model=OtpRequestOut)
async def otp_request(session: SessionDep, payload: OtpRequestInput, request: Request):
    """Envoie un code à 6 chiffres par SMS ou WhatsApp. Même réponse que le numéro ait un compte ou non."""
    return await PhoneAuthService(session).request_code(payload.phone, payload.channel, _client_ip(request))


@router.post("/otp/verify", response_model=OtpVerifyOut)
async def otp_verify(session: SessionDep, payload: OtpVerifyInput):
    """Vérifie le code : session ouverte (numéro connu) ou jeton d'inscription (numéro nouveau)."""
    return await PhoneAuthService(session).verify_code(payload.phone, payload.code)


@router.post("/otp/signup", response_model=Token, status_code=status.HTTP_201_CREATED)
async def otp_signup(session: SessionDep, payload: PhoneSignupInput):
    """Termine l'inscription d'un numéro vérifié : nom et profil."""
    return await PhoneAuthService(session).complete_signup(payload.signup_token, payload.name, payload.kind)
