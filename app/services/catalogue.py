import re
import uuid
from uuid import UUID

from fastapi import UploadFile
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import Select, and_, distinct, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.services.pricing import clean_tiers
from app.core.config import settings
from app.core.db import constraint_name
from app.core.exceptions import BusinessRuleError, ConflictError, NotFoundError
from app.core import storage
from app.core.pagination import paginate
from app.models.catalogue import (
    CatalogueCrossReference, CatalogueFitment, CatalogueItem, CataloguePhoto,
)
from app.models.part import Part
from app.models.vehicle_brand import VehicleBrand
from app.models.vehicle_model import VehicleModel
from app.schemas.catalogue import (
    CatalogueItemCreate, CatalogueItemUpdate, CrossReferenceInput, FitmentInput, PhotoUpdate,
)
from app.services.catalogue_images import ProcessedImage, process_image
from app.services.remote_image import fetch_image

SIMILARITY_THRESHOLD = 0.3
MAX_PHOTOS_PER_ITEM = 12
_REF_UNIQUE = {"catalogue_items_reference_key", "ix_catalogue_items_reference"}


def _clean(v: str | None) -> str | None:
    if v is None:
        return None
    v = v.strip()
    return v or None


def _norm_ref(col):
    """Référence normalisée : minuscules, sans espaces/tirets/points (04152-YZZA1 == 04152yzza1)."""
    return func.regexp_replace(func.lower(col), "[^a-z0-9]", "", "g")


def _norm_ref_py(v: str) -> str:
    return "".join(c for c in v.lower() if c.isalnum())


_ACCENTS_FROM = "àâäáãçéèêëîïíìôöóòõùûüúÿñ"
_ACCENTS_TO = "aaaaaceeeeiiiiooooouuuuyn"
_FOLD_TABLE = str.maketrans(_ACCENTS_FROM, _ACCENTS_TO)


def _fold(col):
    """Minuscules sans accents, côté SQL (sans extension unaccent)."""
    return func.translate(func.lower(col), _ACCENTS_FROM, _ACCENTS_TO)


def _glue(col):
    """Texte « collé » côté SQL : sans accents, espaces ni tirets (« Pare-brise » → « parebrise »)."""
    return func.regexp_replace(_fold(col), "[^a-z0-9]", "", "g")


def _glue_py(v: str) -> str:
    return re.sub(r"[^a-z0-9]", "", v.lower().translate(_FOLD_TABLE))


# Faute de frappe tolérée dans un mot de 5 lettres ou plus (« plakette », « philtre », « baterie »).
TYPO_SIMILARITY = 0.36


def _search_words(term: str) -> list[str]:
    """« Plaquettes avant Corolla » → ['plaquettes', 'avant', 'corolla'] (sans accents, 2 lettres min.)."""
    return [w for w in re.split(r"[^a-z0-9]+", term.lower().translate(_FOLD_TABLE)) if len(w) >= 2]


def _word_condition(word: str, synonyms: list[str] | None = None, *, typo: bool = False):
    """Un mot de la recherche (ou l'un de ses synonymes), trouvé n'importe où dans la fiche."""
    alts = [word, *[w for w in (synonyms or []) if w != word]]
    return or_(*(_one_word_condition(w, typo=typo and w == word) for w in alts))


def _one_word_condition(word: str, *, typo: bool = False):
    """Un mot trouvé dans la désignation, la catégorie, le fabricant, la référence
    ou la marque / le modèle d'un véhicule compatible. Les 5 premières lettres suffisent pour
    les mots de la pièce (pluriels, fautes de fin : « plaquettes » ≈ « plaquette ») ; les mots collés
    (« parebrise », « 10w40 ») et les fautes au début (« plakette ») sont aussi retrouvés."""
    stem = word[:5] if len(word) > 5 else word
    like = f"%{_escape_like(stem)}%"
    whole = f"%{_escape_like(word)}%"
    fuzzy = (
        [func.word_similarity(word, _fold(CatalogueItem.designation)) >= TYPO_SIMILARITY]
        if typo and len(word) >= 5 and not any(c.isdigit() for c in word) else []
    )
    return or_(
        *fuzzy,
        _glue(CatalogueItem.designation).like(like, escape="\\"),
        _glue(func.coalesce(CatalogueItem.category, "")).like(like, escape="\\"),
        _fold(CatalogueItem.designation).like(like, escape="\\"),
        _fold(func.coalesce(CatalogueItem.category, "")).like(like, escape="\\"),
        _fold(func.coalesce(CatalogueItem.manufacturer, "")).like(like, escape="\\"),
        _norm_ref(CatalogueItem.reference).like(f"%{_norm_ref_py(word)}%"),
        CatalogueItem.fitments.any(
            CatalogueFitment.vehicle_model.has(
                or_(
                    _fold(VehicleModel.name).like(whole, escape="\\"),
                    VehicleModel.brand.has(_fold(VehicleBrand.name).like(whole, escape="\\")),
                )
            )
        ),
    )


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _photo_urls(photo_id: UUID) -> tuple[str, str]:
    base = f"{settings.API_V1_PREFIX}/catalogue/photos/{photo_id}"
    return base, f"{base}/thumbnail"


def _clean_specs(specs) -> list[dict]:
    """Nettoie les caractéristiques (espaces, lignes vides, doublons de libellé)."""
    out, seen = [], set()
    for s in specs or []:
        label = (s.label if hasattr(s, "label") else s["label"]).strip()
        value = (s.value if hasattr(s, "value") else s["value"]).strip()
        if not label or not value or label.lower() in seen:
            continue
        seen.add(label.lower())
        out.append({"label": label, "value": value})
    return out


def serialize_photo(p: CataloguePhoto) -> dict:
    url, thumb = _photo_urls(p.id)
    return {
        "id": p.id, "caption": p.caption, "is_primary": p.is_primary, "position": p.position,
        "content_type": p.content_type, "width": p.width, "height": p.height,
        "size_bytes": p.size_bytes, "url": url, "thumbnail_url": thumb,
        "source": p.source, "source_url": p.source_url,
        "created_at": p.created_at,
    }


def serialize_item(item: CatalogueItem) -> dict:
    fitments = sorted(
        (
            {
                "id": f.id,
                "vehicle_model_id": f.vehicle_model_id,
                "vehicle_model_name": f.vehicle_model.name,
                "brand_id": f.vehicle_model.brand_id,
                "brand_name": f.vehicle_model.brand.name,
                "year_from": f.year_from, "year_to": f.year_to,
                "engine": f.engine, "notes": f.notes,
            }
            for f in item.fitments
        ),
        key=lambda f: ((f["brand_name"] or "").lower(), f["vehicle_model_name"].lower(), f["year_from"] or 0),
    )
    part = item.part
    return {
        "id": item.id, "reference": item.reference, "designation": item.designation,
        "manufacturer": item.manufacturer, "category": item.category,
        "description": item.description, "notes": item.notes,
        "specs": item.specs or [],
        "part": {"id": part.id, "reference": part.reference, "designation": part.designation} if part else None,
        "fitments": fitments,
        "cross_references": [
            {"id": x.id, "brand": x.brand, "reference": x.reference, "kind": x.kind, "notes": x.notes}
            for x in item.cross_references
        ],
        "photos": [serialize_photo(p) for p in item.photos],
        "is_universal": not item.fitments,
        "price": item.price, "stock_quantity": item.stock_quantity,
        "delivery_days": item.delivery_days, "is_published": item.is_published,
        "purchase_price": item.purchase_price,
        "condition": item.condition, "condition_grade": item.condition_grade,
        "condition_notes": item.condition_notes, "warranty_days": item.warranty_days,
        "price_tiers": item.price_tiers or [],
        "created_at": item.created_at, "updated_at": item.updated_at,
    }


def serialize_summary(item: CatalogueItem) -> dict:
    brands = sorted({f.vehicle_model.brand.name for f in item.fitments if f.vehicle_model.brand.name})
    photo = item.photos[0] if item.photos else None
    return {
        "id": item.id, "reference": item.reference, "designation": item.designation,
        "manufacturer": item.manufacturer, "category": item.category,
        "brands": brands,
        "fitment_count": len(item.fitments),
        "cross_reference_count": len(item.cross_references),
        "is_universal": not item.fitments,
        "thumbnail_url": _photo_urls(photo.id)[1] if photo else None,
        "price": item.price, "stock_quantity": item.stock_quantity,
        "delivery_days": item.delivery_days, "is_published": item.is_published,
        "condition": item.condition, "condition_grade": item.condition_grade,
        "updated_at": item.updated_at,
    }


def matched_reference(item: CatalogueItem, term: str) -> dict | None:
    """La référence d'origine (OEM) ou équivalente qui a fait trouver la pièce, à montrer au client :
    « Correspond à la réf. Toyota 04152-YZZA1 ». Rien si c'est la référence Kickas elle-même ou un nom."""
    norm = _norm_ref_py(term)
    # Une référence a des chiffres ; « filtre » ou « bosch » ne sont pas des références.
    if len(norm) < 4 or not any(c.isdigit() for c in norm):
        return None
    if norm in _norm_ref_py(item.reference):
        return None
    order = {"oem": 0, "equivalent": 1, "aftermarket": 2}
    hits = [x for x in item.cross_references if norm in _norm_ref_py(x.reference)]
    if not hits:
        return None
    best = min(hits, key=lambda x: (_norm_ref_py(x.reference) != norm, order.get(x.kind, 3)))
    return {"brand": best.brand, "reference": best.reference, "kind": best.kind}


class CatalogueService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # --- lecture -----------------------------------------------------------

    def _eager(self, stmt: Select) -> Select:
        return stmt.options(
            selectinload(CatalogueItem.fitments)
            .selectinload(CatalogueFitment.vehicle_model)
            .selectinload(VehicleModel.brand),
            selectinload(CatalogueItem.cross_references),
            selectinload(CatalogueItem.photos),
            selectinload(CatalogueItem.part),
        )

    async def _load(self, item_id: UUID) -> CatalogueItem:
        item = await self.session.scalar(
            self._eager(select(CatalogueItem).where(CatalogueItem.id == item_id))
            .execution_options(populate_existing=True)
        )
        if item is None:
            raise NotFoundError(f"Fiche catalogue {item_id} introuvable.")
        return item

    async def get_detail(self, item_id: UUID) -> dict:
        return serialize_item(await self._load(item_id))

    async def list_items(
        self, *, search, brand_id, vehicle_model_id, year, category, manufacturer,
        universal, page, limit, published=None, in_stock=None, serializer=None, condition=None,
    ):
        stmt = self._eager(select(CatalogueItem))
        if condition:
            stmt = stmt.where(CatalogueItem.condition == condition)
        if published is not None:
            stmt = stmt.where(CatalogueItem.is_published.is_(published))
        if in_stock is True:
            stmt = stmt.where(CatalogueItem.stock_quantity > 0)
        elif in_stock is False:
            stmt = stmt.where(CatalogueItem.stock_quantity == 0)

        if vehicle_model_id is not None or brand_id is not None or year is not None:
            conds = []
            if vehicle_model_id is not None:
                conds.append(CatalogueFitment.vehicle_model_id == vehicle_model_id)
            if brand_id is not None:
                conds.append(CatalogueFitment.vehicle_model.has(VehicleModel.brand_id == brand_id))
            if year is not None:
                conds.append(or_(CatalogueFitment.year_from.is_(None), CatalogueFitment.year_from <= year))
                conds.append(or_(CatalogueFitment.year_to.is_(None), CatalogueFitment.year_to >= year))
            stmt = stmt.where(CatalogueItem.fitments.any(and_(*conds)))
        if universal is True:
            stmt = stmt.where(~CatalogueItem.fitments.any())
        elif universal is False:
            stmt = stmt.where(CatalogueItem.fitments.any())
        if category:
            stmt = stmt.where(func.lower(CatalogueItem.category) == category.strip().lower())
        if manufacturer:
            stmt = stmt.where(func.lower(CatalogueItem.manufacturer) == manufacturer.strip().lower())

        if search and search.strip():
            groups = await self._synonyms()
            term = search.strip()
            # Fautes de frappe tolérées seulement pour les mots que le catalogue ne connaît pas
            # (« plakette », « baterie ») : « phare » ne doit pas trouver « pare-brise ».
            unknown = {w for w in _search_words(term) if not await self._known_word(w, groups.get(w))}
            items, total = await paginate(
                self.session, self._search(stmt, term, groups, typos=unknown), page=page, limit=limit)
        else:
            stmt = stmt.order_by(CatalogueItem.designation, CatalogueItem.reference)
            items, total = await paginate(self.session, stmt, page=page, limit=limit)
        out = [(serializer or serialize_summary)(i) for i in items]
        if search and search.strip():
            for row, item in zip(out, items):
                row["matched_reference"] = matched_reference(item, search)
        return out, total

    @staticmethod
    def _search(stmt: Select, term: str, groups: dict[str, list[str]], *, typos: set[str]) -> Select:
        """Pièces qui répondent à la recherche : référence (Kickas, d'origine ou équivalente),
        nom, fabricant, véhicule compatible ; mots collés et synonymes compris."""
        like = f"%{_escape_like(term)}%"
        norm = _norm_ref_py(term)
        ref_conds = [CatalogueItem.reference.ilike(like, escape="\\")]
        xref_conds = [
            CatalogueCrossReference.reference.ilike(like, escape="\\"),
            CatalogueCrossReference.brand.ilike(like, escape="\\"),
        ]
        if norm:
            norm_like = f"%{norm}%"
            ref_conds.append(_norm_ref(CatalogueItem.reference).like(norm_like))
            xref_conds.append(_norm_ref(CatalogueCrossReference.reference).like(norm_like))
        des_sim = func.similarity(CatalogueItem.designation, term)
        # Tous les mots retrouvés quelque part : « plaquette corolla », « filtre a huile ».
        words = _search_words(term)
        all_words = [and_(*(_word_condition(w, groups.get(w), typo=w in typos) for w in words))] if words else []
        glued = _glue_py(term)
        if len(glued) >= 4:
            # Toute la recherche collée : « pare brise » ≈ « Pare-brise », « 10 w 40 » ≈ « 10W-40 ».
            all_words.append(_glue(CatalogueItem.designation).like(f"%{_escape_like(glued)}%", escape="\\"))
        return stmt.where(
            or_(
                *all_words,
                *ref_conds,
                CatalogueItem.designation.ilike(like, escape="\\"),
                CatalogueItem.manufacturer.ilike(like, escape="\\"),
                des_sim > SIMILARITY_THRESHOLD,
                CatalogueItem.cross_references.any(or_(*xref_conds)),
            )
        ).order_by(
            (_norm_ref(CatalogueItem.reference) == norm).desc(),
            CatalogueItem.cross_references.any(_norm_ref(CatalogueCrossReference.reference) == norm).desc(),
            des_sim.desc(),
            CatalogueItem.designation,
        )

    async def _known_word(self, word: str, synonyms: list[str] | None) -> bool:
        """Le mot (ou un synonyme) figure-t-il tel quel quelque part dans le catalogue ?"""
        return bool(await self.session.scalar(
            select(select(CatalogueItem.id).where(_word_condition(word, synonyms)).exists())
        ))

    async def _synonyms(self) -> dict[str, list[str]]:
        """Mot → mots équivalents (groupes de l'équipe)."""
        from app.models.search_synonym import SearchSynonym
        out: dict[str, list[str]] = {}
        for words in await self.session.scalars(select(SearchSynonym.words)):
            for w in words:
                out.setdefault(w, [])
                out[w] += [x for x in words if x != w and x not in out[w]]
        return out

    async def facets(self) -> dict:
        cats = await self.session.scalars(
            select(distinct(CatalogueItem.category))
            .where(CatalogueItem.category.is_not(None)).order_by(CatalogueItem.category)
        )
        mans = await self.session.scalars(
            select(distinct(CatalogueItem.manufacturer))
            .where(CatalogueItem.manufacturer.is_not(None)).order_by(CatalogueItem.manufacturer)
        )
        return {"categories": list(cats), "manufacturers": list(mans)}

    # --- écriture ----------------------------------------------------------

    async def create(self, data: CatalogueItemCreate) -> dict:
        item = CatalogueItem(
            reference=data.reference.strip(),
            designation=data.designation.strip(),
            manufacturer=_clean(data.manufacturer),
            category=_clean(data.category),
            description=_clean(data.description),
            notes=_clean(data.notes),
            specs=_clean_specs(data.specs),
            price=data.price, purchase_price=data.purchase_price,
            stock_quantity=data.stock_quantity, delivery_days=data.delivery_days,
            is_published=data.is_published,
            part_id=await self._check_part(data.part_id),
            condition=data.condition,
            condition_grade=data.condition_grade if data.condition != "new" else None,
            condition_notes=_clean(data.condition_notes),
            warranty_days=data.warranty_days,
            price_tiers=clean_tiers(data.price_tiers, data.price),
        )
        item.fitments = await self._build_fitments(data.fitments)
        item.cross_references = self._build_xrefs(data.cross_references)
        self.session.add(item)
        await self._commit(item.reference)
        return await self.get_detail(item.id)

    async def update(self, item_id: UUID, data: CatalogueItemUpdate) -> dict:
        item = await self._load(item_id)
        fields = data.model_dump(exclude_unset=True)

        for key in ("reference", "designation"):
            if fields.get(key) is not None:
                setattr(item, key, fields[key].strip())
        for key in ("manufacturer", "category", "description", "notes"):
            if key in fields:
                setattr(item, key, _clean(fields[key]))
        for key in ("price", "purchase_price", "delivery_days", "warranty_days", "condition_grade"):   # null autorisé
            if key in fields:
                setattr(item, key, fields[key])
        if fields.get("condition") is not None:
            item.condition = fields["condition"]
        if item.condition == "new":
            item.condition_grade = None
        if "condition_notes" in fields:
            item.condition_notes = _clean(fields["condition_notes"])
        if data.price_tiers is not None:
            item.price_tiers = clean_tiers(data.price_tiers, item.price)
        elif "price" in fields and item.price_tiers:
            item.price_tiers = clean_tiers(item.price_tiers, item.price)   # revalide face au nouveau prix
        for key in ("stock_quantity", "is_published"):
            if fields.get(key) is not None:
                setattr(item, key, fields[key])
        if data.specs is not None:
            item.specs = _clean_specs(data.specs)
        if "part_id" in fields:
            item.part_id = await self._check_part(fields["part_id"])
        if data.fitments is not None:
            item.fitments.clear()
            await self.session.flush()      # libère la contrainte unique avant réinsertion
            item.fitments.extend(await self._build_fitments(data.fitments))
        if data.cross_references is not None:
            item.cross_references.clear()
            await self.session.flush()
            item.cross_references.extend(self._build_xrefs(data.cross_references))

        item.updated_at = func.now()        # aussi quand seules les listes changent
        await self._commit(item.reference)
        return await self.get_detail(item.id)

    async def adjust_stock(self, item_id: UUID, *, set_to: int | None, delta: int | None) -> dict:
        """Mise à jour atomique du stock (pas d'écrasement si une commande passe en même temps)."""
        new_value = set_to if set_to is not None else CatalogueItem.stock_quantity + delta
        res = await self.session.execute(
            update(CatalogueItem)
            .where(CatalogueItem.id == item_id)
            .where(CatalogueItem.stock_quantity + (delta or 0) >= 0)
            .values(stock_quantity=new_value, updated_at=func.now())
            .returning(CatalogueItem.id)
        )
        if res.scalar_one_or_none() is None:
            await self.session.rollback()
            await self._load(item_id)   # 404 si la fiche n'existe pas
            raise BusinessRuleError("Le stock ne peut pas devenir négatif.")
        await self.session.commit()
        return await self.get_detail(item_id)

    async def delete(self, item_id: UUID) -> None:
        item = await self._load(item_id)
        keys = [k for p in item.photos for k in (p.storage_key, p.thumbnail_key)]
        await self.session.delete(item)
        await self.session.commit()
        await storage.delete_objects(keys)

    # --- photos ------------------------------------------------------------

    async def add_photos(self, item_id: UUID, files: list[UploadFile], caption: str | None) -> list[dict]:
        """Photos choisies dans la galerie / l'appareil (multipart)."""
        if not files:
            raise BusinessRuleError("Aucun fichier reçu.")
        item = await self._load(item_id)
        self._check_quota(item, len(files))
        images = []
        for f in files:
            images.append(await run_in_threadpool(process_image, await f.read()))
        return await self._store_photos(item, [(img, None) for img in images], caption)

    async def add_photo_from_url(self, item_id: UUID, url: str, caption: str | None) -> dict:
        """Photo importée depuis un lien en ligne : téléchargée puis copiée dans S3."""
        item = await self._load(item_id)
        self._check_quota(item, 1)
        raw = await fetch_image(url)
        img = await run_in_threadpool(process_image, raw)
        return (await self._store_photos(item, [(img, url.strip())], caption))[0]

    def _check_quota(self, item: CatalogueItem, adding: int) -> None:
        if len(item.photos) + adding > MAX_PHOTOS_PER_ITEM:
            raise BusinessRuleError(f"{MAX_PHOTOS_PER_ITEM} photos maximum par fiche.")

    async def _store_photos(
        self, item: CatalogueItem, images: list[tuple[ProcessedImage, str | None]], caption: str | None,
    ) -> list[dict]:
        next_pos = max((p.position for p in item.photos), default=-1) + 1
        has_primary = any(p.is_primary for p in item.photos)
        prefix = settings.S3_KEY_PREFIX.strip("/")
        uploaded: list[str] = []
        created: list[CataloguePhoto] = []
        try:
            for img, source_url in images:
                photo_id = uuid.uuid4()
                key = f"{prefix}/{item.id}/{photo_id}.jpg"
                thumb_key = f"{prefix}/{item.id}/{photo_id}_thumb.jpg"
                await storage.put_object(key, img.data, img.content_type)
                uploaded.append(key)
                await storage.put_object(thumb_key, img.thumbnail, img.content_type)
                uploaded.append(thumb_key)
                photo = CataloguePhoto(
                    id=photo_id, item_id=item.id, caption=_clean(caption), position=next_pos,
                    is_primary=not has_primary and not created,
                    content_type=img.content_type, width=img.width, height=img.height,
                    size_bytes=len(img.data), storage_key=key, thumbnail_key=thumb_key,
                    source="url" if source_url else "upload", source_url=source_url,
                )
                next_pos += 1
                self.session.add(photo)
                created.append(photo)
            await self.session.commit()
        except BaseException:
            await self.session.rollback()
            await storage.delete_objects(uploaded)   # pas d'objets orphelins
            raise
        for p in created:
            await self.session.refresh(p, attribute_names=["created_at"])
        return [serialize_photo(p) for p in created]

    async def update_photo(self, item_id: UUID, photo_id: UUID, data: PhotoUpdate) -> dict:
        photo = await self._get_photo(photo_id, item_id=item_id)
        fields = data.model_dump(exclude_unset=True)
        if "caption" in fields:
            photo.caption = _clean(fields["caption"])
        if fields.get("position") is not None:
            photo.position = fields["position"]
        if fields.get("is_primary") is True:
            await self.session.execute(
                update(CataloguePhoto)
                .where(CataloguePhoto.item_id == item_id, CataloguePhoto.id != photo_id)
                .values(is_primary=False)
            )
            photo.is_primary = True
        elif fields.get("is_primary") is False:
            photo.is_primary = False
        await self.session.commit()
        return serialize_photo(photo)

    async def delete_photo(self, item_id: UUID, photo_id: UUID) -> None:
        photo = await self._get_photo(photo_id, item_id=item_id)
        was_primary = photo.is_primary
        await self.session.delete(photo)
        await self.session.flush()
        if was_primary:   # promeut la photo suivante comme principale
            nxt = await self.session.scalar(
                select(CataloguePhoto).where(CataloguePhoto.item_id == item_id)
                .order_by(CataloguePhoto.position, CataloguePhoto.created_at).limit(1)
            )
            if nxt is not None:
                nxt.is_primary = True
        await self.session.commit()
        await storage.delete_objects([photo.storage_key, photo.thumbnail_key])

    async def photo_location(self, photo_id: UUID, *, thumbnail: bool) -> str:
        """URL navigateur de l'image dans S3 (signée, ou publique si S3_PUBLIC_BASE_URL)."""
        col = CataloguePhoto.thumbnail_key if thumbnail else CataloguePhoto.storage_key
        key = await self.session.scalar(select(col).where(CataloguePhoto.id == photo_id))
        if key is None:
            raise NotFoundError("Photo introuvable.")
        return storage.public_url(key)

    # --- helpers -----------------------------------------------------------

    async def _get_photo(self, photo_id: UUID, *, item_id: UUID) -> CataloguePhoto:
        photo = await self.session.scalar(
            select(CataloguePhoto).where(
                CataloguePhoto.id == photo_id, CataloguePhoto.item_id == item_id
            )
        )
        if photo is None:
            raise NotFoundError("Photo introuvable.")
        return photo

    async def _check_part(self, part_id: UUID | None) -> UUID | None:
        if part_id is None:
            return None
        if await self.session.get(Part, part_id) is None:
            raise NotFoundError(f"Pièce de stock {part_id} introuvable.")
        return part_id

    async def _build_fitments(self, fitments: list[FitmentInput]) -> list[CatalogueFitment]:
        if not fitments:
            return []
        ids = [f.vehicle_model_id for f in fitments]
        if len(set(ids)) != len(ids):
            raise BusinessRuleError("Un même modèle de véhicule est listé plusieurs fois.")
        models = {
            m.id: m
            for m in await self.session.scalars(
                select(VehicleModel).options(selectinload(VehicleModel.brand))
                .where(VehicleModel.id.in_(ids))
            )
        }
        missing = set(ids) - models.keys()
        if missing:
            raise NotFoundError(f"Modèle(s) introuvable(s) : {', '.join(map(str, missing))}")
        return [
            CatalogueFitment(
                vehicle_model=models[f.vehicle_model_id],
                year_from=f.year_from, year_to=f.year_to,
                engine=_clean(f.engine), notes=_clean(f.notes),
            )
            for f in fitments
        ]

    def _build_xrefs(self, xrefs: list[CrossReferenceInput]) -> list[CatalogueCrossReference]:
        seen: set[tuple[str, str]] = set()
        out = []
        for x in xrefs:
            key = (x.brand.strip().lower(), _norm_ref_py(x.reference))
            if key in seen:
                continue          # doublon silencieusement ignoré
            seen.add(key)
            out.append(CatalogueCrossReference(
                brand=x.brand.strip(), reference=x.reference.strip(),
                kind=x.kind, notes=_clean(x.notes),
            ))
        return out

    async def _commit(self, reference: str) -> None:
        try:
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            if constraint_name(exc) in _REF_UNIQUE:
                raise ConflictError(f"La référence « {reference} » existe déjà au catalogue.") from exc
            raise
