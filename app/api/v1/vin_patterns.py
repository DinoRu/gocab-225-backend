"""Table VIN Kickas (équipe) : correspondances WMI + VDS → modèle apprises des clients, à valider."""
from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import aliased

from app.api.auth_deps import AdminOnly
from app.api.deps import SessionDep
from app.core.exceptions import BusinessRuleError, NotFoundError
from app.core.pagination import PaginationDep, paginate
from app.models.vehicle_brand import VehicleBrand
from app.models.vehicle_model import VehicleModel
from app.models.vin import VinObservation, VinPattern
from app.schemas.common import to_page
from app.services.vin import VIN_RE, WMI, code_of, normalize

router = APIRouter(prefix="/vin-patterns", tags=["vin-patterns"])


class PatternStatus(BaseModel):
    status: Literal["learned", "verified", "rejected"]


class PatternCreate(BaseModel):
    """Correspondance saisie par l'équipe (documentation constructeur, véhicule vu en magasin…) : validée d'office."""
    vin: str | None = Field(default=None, description="Un VIN complet : on en garde le code (caractères 1 à 8).")
    wmi: str | None = Field(default=None, min_length=3, max_length=3)
    vds: str | None = Field(default=None, min_length=5, max_length=5)
    vehicle_model_id: UUID


async def _serialize(session, rows: list[VinPattern]) -> list[dict]:
    if not rows:
        return []
    codes = {(p.wmi, p.vds) for p in rows}
    # Autres modèles proposés pour le même code : un code ambigu demande un arbitrage.
    code = func.concat(VinPattern.wmi, VinPattern.vds)
    rivals = dict((await session.execute(
        select(code, func.count())
        .where(code.in_([w + v for w, v in codes]),
               VinPattern.status != "rejected", or_(VinPattern.vins > 0, VinPattern.status == "verified"))
        .group_by(code)
    )).all())
    brands = dict((await session.execute(
        select(VehicleModel.id, VehicleBrand.name).join(VehicleBrand, VehicleBrand.id == VehicleModel.brand_id)
        .where(VehicleModel.id.in_({p.vehicle_model_id for p in rows}))
    )).all())
    return [{
        "id": p.id, "wmi": p.wmi, "vds": p.vds, "code": p.wmi + p.vds,
        "manufacturer": (WMI.get(p.wmi) or (None, None))[1],
        "vehicle_model_id": p.vehicle_model_id, "model_name": p.model.name if p.model else None,
        "brand_name": brands.get(p.vehicle_model_id),
        "vins": p.vins, "year_min": p.year_min, "year_max": p.year_max, "status": p.status,
        "competing": max(rivals.get(p.wmi + p.vds, 1) - 1, 0),
        "reviewed_at": p.reviewed_at, "updated_at": p.updated_at,
    } for p in rows]


@router.get("")
async def list_patterns(
    session: SessionDep, pagination: PaginationDep, _user: AdminOnly,
    status_: Annotated[Literal["learned", "verified", "rejected"] | None, Query(alias="status")] = None,
    search: Annotated[str | None, Query(max_length=40)] = None,
):
    """Correspondances, les plus vues d'abord ; `search` : code VIN, marque ou modèle."""
    m, b = aliased(VehicleModel), aliased(VehicleBrand)
    stmt = (select(VinPattern).join(m, m.id == VinPattern.vehicle_model_id).join(b, b.id == m.brand_id)
            .order_by(VinPattern.vins.desc(), VinPattern.updated_at.desc()))
    if status_:
        stmt = stmt.where(VinPattern.status == status_)
    if search and search.strip():
        q = search.strip()
        code = normalize(q)
        stmt = stmt.where(or_(
            func.concat(VinPattern.wmi, VinPattern.vds).startswith(code[:8]) if code else False,
            m.name.ilike(f"%{q}%"), b.name.ilike(f"%{q}%"),
        ))
    items, total = await paginate(session, stmt, page=pagination.page, limit=pagination.limit)
    counts = dict((await session.execute(select(VinPattern.status, func.count()).group_by(VinPattern.status))).all())
    page = to_page(await _serialize(session, items), total=total, page=pagination.page, limit=pagination.limit)
    page["counts"] = {s: counts.get(s, 0) for s in ("learned", "verified", "rejected")}
    page["observations"] = await session.scalar(select(func.count()).select_from(VinObservation))
    return page


@router.patch("/{pattern_id}")
async def review_pattern(pattern_id: UUID, payload: PatternStatus, session: SessionDep, user: AdminOnly):
    p = await session.get(VinPattern, pattern_id)
    if p is None:
        raise NotFoundError("Correspondance introuvable.")
    p.status = payload.status
    p.reviewed_by_id, p.reviewed_at = (None, None) if payload.status == "learned" else (
        user.id, datetime.now(timezone.utc))
    await session.commit()
    await session.refresh(p)
    return (await _serialize(session, [p]))[0]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_pattern(payload: PatternCreate, session: SessionDep, user: AdminOnly):
    if payload.vin:
        vin = normalize(payload.vin)
        if not VIN_RE.match(vin):
            raise BusinessRuleError("Un VIN compte 17 caractères (lettres et chiffres, sans I, O ni Q).")
        wmi, vds = code_of(vin)
    elif payload.wmi and payload.vds:
        wmi, vds = normalize(payload.wmi), normalize(payload.vds)
        if not VIN_RE.match(wmi + vds + "0" * 9):
            raise BusinessRuleError("Code invalide : lettres et chiffres, sans I, O ni Q.")
    else:
        raise BusinessRuleError("Indiquez un VIN, ou le code constructeur et le VDS.")
    if await session.get(VehicleModel, payload.vehicle_model_id) is None:
        raise NotFoundError("Modèle introuvable.")
    p = await session.scalar(select(VinPattern).where(
        VinPattern.wmi == wmi, VinPattern.vds == vds, VinPattern.vehicle_model_id == payload.vehicle_model_id))
    if p is None:
        p = VinPattern(wmi=wmi, vds=vds, vehicle_model_id=payload.vehicle_model_id)
        session.add(p)
    p.status, p.reviewed_by_id, p.reviewed_at = "verified", user.id, datetime.now(timezone.utc)
    await session.commit()
    await session.refresh(p)
    return (await _serialize(session, [p]))[0]
