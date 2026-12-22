
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer

from app.api.deps import SessionDep
from app.core.security import decode_access_token
from app.models.user import User
from app.services.auth import AuthService

# tokenUrl = l'endpoint de login (pour la doc Swagger et le bouton "Authorize").
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")
_optional_oauth2 = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login", auto_error=False)

_CREDENTIALS_EXC = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Non authentifié.",
    headers={"WWW-Authenticate": "Bearer"},
)


async def get_current_user(
    session: SessionDep,
    token: Annotated[str, Depends(oauth2_scheme)],
) -> User:
    payload = decode_access_token(token)
    if payload is None:
        raise _CREDENTIALS_EXC
    sub = payload.get("sub")
    if sub is None:
        raise _CREDENTIALS_EXC
    try:
        user_id = UUID(sub)
    except (ValueError, TypeError):
        raise _CREDENTIALS_EXC

    user = await AuthService(session).get_user(user_id)
    if user is None or not user.is_active:
        raise _CREDENTIALS_EXC
    return user


CurrentUserDep = Annotated[User, Depends(get_current_user)]


def require_role(*allowed_roles: str):
    """Fabrique une dépendance qui n'autorise que certains rôles.
    Usage : dependencies=[Depends(require_role("admin"))]
       ou  : user: Annotated[User, Depends(require_role("admin", "magazinier"))]
    """
    async def _guard(user: CurrentUserDep) -> User:
        if user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Vous n'avez pas les droits pour cette action.",
            )
        return user
    return _guard


# Raccourcis prêts à l'emploi pour la tranche 2.
AdminOnly = Annotated[User, Depends(require_role("admin"))]
AnyUser = Annotated[User, Depends(require_role("admin", "magazinier", "centre"))]
ShopUser = Annotated[User, Depends(require_role("admin", "client"))]   # consultation boutique
ClientUser = Annotated[User, Depends(require_role("client"))]          # panier / commandes


async def get_shop_visitor(
    session: SessionDep, token: Annotated[str | None, Depends(_optional_oauth2)]
) -> User | None:
    """Boutique ouverte à tous : None pour un visiteur sans compte.
    Un jeton présent mais expiré reste une erreur 401 : l'application le renouvelle, au lieu de
    montrer sans prévenir la boutique d'un visiteur à un client connecté (prix pro, avis…)."""
    if not token:
        return None
    user = await get_current_user(session, token)
    if user.role not in ("admin", "client"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Vous n'avez pas les droits pour cette action.",
        )
    return user


ShopVisitor = Annotated[User | None, Depends(get_shop_visitor)]        # consultation, avec ou sans compte


async def forbid_client(
    session: SessionDep, token: Annotated[str | None, Depends(_optional_oauth2)]
) -> None:
    """Interdit aux comptes « client » l'accès aux modules internes.
    Appliquée au niveau des routers internes. Sans jeton, ne change rien au comportement
    existant de la route (chaque route garde ses propres exigences d'authentification)."""
    if not token:
        return
    payload = decode_access_token(token)
    sub = payload.get("sub") if payload else None
    try:
        user_id = UUID(sub) if sub else None
    except (ValueError, TypeError):
        return
    if user_id is None:
        return
    user = await AuthService(session).get_user(user_id)
    if user is not None and user.role == "client":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Vous n'avez pas les droits pour cette action.",
        )
