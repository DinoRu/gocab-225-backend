"""Synonymes de la recherche boutique : mots du terrain qui désignent la même pièce.

Un groupe = des mots équivalents (« disque, disc, disk »). Chercher l'un trouve les pièces
qui contiennent n'importe lequel. Les mots sont stockés « collés » : minuscules, sans accents
ni espaces ni tirets (« pare-brise » → « parebrise »). L'équipe les enrichit depuis l'admin.
"""
from sqlalchemy import String
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, TimestampMixin, UUIDMixin


class SearchSynonym(Base, UUIDMixin, TimestampMixin):
    __tablename__ = "search_synonyms"

    words: Mapped[list[str]] = mapped_column(ARRAY(String(60)), nullable=False)
    note: Mapped[str | None] = mapped_column(String(200))
