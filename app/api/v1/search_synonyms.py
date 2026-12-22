"""Synonymes de la recherche boutique (équipe) : groupes de mots équivalents."""
from uuid import UUID

from fastapi import APIRouter, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.auth_deps import AdminOnly
from app.api.deps import SessionDep
from app.core.exceptions import BusinessRuleError, NotFoundError
from app.models.search_synonym import SearchSynonym
from app.services.catalogue import _glue_py

router = APIRouter(prefix="/search-synonyms", tags=["search-synonyms"])


class SynonymIn(BaseModel):
    words: list[str] = Field(min_length=2, max_length=20)
    note: str | None = Field(default=None, max_length=200)


def _serialize(g: SearchSynonym) -> dict:
    return {"id": g.id, "words": g.words, "note": g.note, "updated_at": g.updated_at}


def _clean(words: list[str]) -> list[str]:
    out: list[str] = []
    for w in words:
        g = _glue_py(w)[:60]
        if len(g) >= 2 and g not in out:
            out.append(g)
    if len(out) < 2:
        raise BusinessRuleError("Indiquez au moins deux mots différents (2 lettres ou plus).")
    return out


async def _check_unique(session, words: list[str], skip: UUID | None = None) -> None:
    """Un mot n'appartient qu'à un groupe : sinon la recherche mélangerait deux familles."""
    for g in await session.scalars(select(SearchSynonym).where(SearchSynonym.words.overlap(words))):
        if g.id != skip:
            both = sorted(set(g.words) & set(words))
            raise BusinessRuleError(f"« {', '.join(both)} » est déjà dans le groupe « {', '.join(g.words)} ».")


@router.get("")
async def list_synonyms(session: SessionDep, _user: AdminOnly):
    rows = await session.scalars(select(SearchSynonym).order_by(SearchSynonym.words))
    return [_serialize(g) for g in rows]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_synonym(payload: SynonymIn, session: SessionDep, _user: AdminOnly):
    words = _clean(payload.words)
    await _check_unique(session, words)
    g = SearchSynonym(words=words, note=(payload.note or "").strip() or None)
    session.add(g)
    await session.commit()
    await session.refresh(g)
    return _serialize(g)


@router.put("/{gid}")
async def update_synonym(gid: UUID, payload: SynonymIn, session: SessionDep, _user: AdminOnly):
    g = await session.get(SearchSynonym, gid)
    if g is None:
        raise NotFoundError("Groupe introuvable.")
    words = _clean(payload.words)
    await _check_unique(session, words, skip=gid)
    g.words, g.note = words, (payload.note or "").strip() or None
    await session.commit()
    await session.refresh(g)
    return _serialize(g)


@router.delete("/{gid}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_synonym(gid: UUID, session: SessionDep, _user: AdminOnly):
    g = await session.get(SearchSynonym, gid)
    if g is None:
        raise NotFoundError("Groupe introuvable.")
    await session.delete(g)
    await session.commit()
