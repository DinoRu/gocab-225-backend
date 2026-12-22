"""Tableau de bord du marketplace (admin)."""
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, Field

from app.api.auth_deps import AdminOnly
from app.api.deps import SessionDep
from app.services.marketplace_stats import MarketplaceStats
from app.services.pro_accounts import ProAccountService

router = APIRouter(prefix="/marketplace", tags=["marketplace — tableau de bord"])


@router.get("/dashboard")
async def marketplace_dashboard(
    session: SessionDep, _user: AdminOnly,
    days: Annotated[int, Query(ge=1, le=365, description="Période analysée (jours)")] = 30,
):
    """Ventes, encaissements, commandes à traiter, top pièces / clients, stock bas."""
    return await MarketplaceStats(session).dashboard(days)


# --- Comptes pro ------------------------------------------------------------------

class ProDecision(BaseModel):
    status: Literal["approved", "rejected", "none"]   # none = désactiver un compte pro
    note: str | None = Field(default=None, max_length=300)


@router.get("/pro-accounts")
async def list_pro_accounts(
    session: SessionDep, _user: AdminOnly,
    status: Annotated[Literal["pending", "approved", "rejected"] | None, Query()] = None,
):
    return await ProAccountService(session).admin_list(status)


@router.post("/pro-accounts/{client_id}/decision")
async def decide_pro_account(client_id: UUID, payload: ProDecision, session: SessionDep, user: AdminOnly):
    return await ProAccountService(session).decide(user, client_id, payload.status, payload.note)


@router.get("/pro-accounts/documents/{doc_id}/file", response_class=Response)
async def pro_account_document_file(doc_id: UUID, session: SessionDep, _user: AdminOnly):
    """Justificatif d'une demande de compte pro (pièce d'identité, photo du local)."""
    data, ctype = await ProAccountService(session).document_file(doc_id, client_id=None)
    return Response(data, media_type=ctype, headers={"Cache-Control": "private, no-store"})
