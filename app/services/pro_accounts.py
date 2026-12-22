"""Comptes professionnels (garages, flottes VTC / taxi, revendeurs) : demande, vérification, validation,
prix par quantité.

Vérification : une demande n'est envoyée qu'avec
- l'emplacement du local (repère écrit + position GPS, en Côte d'Ivoire) ;
- la pièce d'identité du gérant (recto, et verso si besoin : image ou PDF) ;
- au moins une photo du local (garage, magasin) ou de la flotte.
Ces justificatifs sont privés : relayés par l'API au seul client concerné et à l'admin.
"""
import uuid
from decimal import Decimal
from uuid import UUID

from fastapi import UploadFile
from starlette.concurrency import run_in_threadpool
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import storage
from app.core.exceptions import BusinessRuleError, NotFoundError
from app.models.sales import ProDocument, SalesClient
from app.models.user import User
from app.services.catalogue_images import MAX_UPLOAD_BYTES, process_image
from app.services.conversations import post_message
from app.services.shop import utcnow

PRO_TYPES = {
    "garage": "Garage / atelier",
    "fleet_vtc": "Flotte VTC",
    "fleet_taxi": "Flotte taxi / wôrô-wôrô",
    "company": "Entreprise (parc de véhicules)",
    "reseller": "Revendeur de pièces",
}
PRO_STATUS_LABELS = {"none": "Particulier", "pending": "Demande en cours", "approved": "Compte pro",
                     "rejected": "Demande refusée"}


DOC_KINDS = {"id_card": "Pièce d'identité du gérant", "premises": "Photo du local ou de la flotte"}
MAX_DOCS = {"id_card": 2, "premises": 4}
PRIVATE_CACHE = "private, no-store"
# Côte d'Ivoire (avec une marge) : refuse une position saisie par erreur ailleurs.
CI_BOUNDS = {"lat": (4.0, 11.0), "lng": (-9.0, -2.0)}


def serialize_document(d: ProDocument) -> dict:
    return {"id": d.id, "kind": d.kind, "kind_label": DOC_KINDS[d.kind], "content_type": d.content_type,
            "size_bytes": d.size_bytes, "created_at": d.created_at}


def verification(c: SalesClient, docs: list[ProDocument]) -> dict:
    n_id = sum(1 for d in docs if d.kind == "id_card")
    n_premises = sum(1 for d in docs if d.kind == "premises")
    located = c.pro_latitude is not None and c.pro_longitude is not None and bool(c.pro_address)
    return {"id_card": n_id, "premises": n_premises, "location": located,
            "complete": bool(n_id and n_premises and located)}


def serialize_pro(c: SalesClient, *, admin: bool = False, docs: list[ProDocument] | None = None) -> dict:
    data = {
        "status": c.pro_status, "status_label": PRO_STATUS_LABELS.get(c.pro_status, c.pro_status),
        "type": c.pro_type, "type_label": PRO_TYPES.get(c.pro_type or ""),
        "company": c.pro_company, "rccm": c.pro_rccm, "city": c.pro_city, "fleet_size": c.pro_fleet_size,
        "message": c.pro_message, "requested_at": c.pro_requested_at, "reviewed_at": c.pro_reviewed_at,
        # La note du vendeur n'est montrée au client qu'en cas de refus (motif).
        "admin_note": c.pro_admin_note if (admin or c.pro_status == "rejected") else None,
        "address": c.pro_address,
        "latitude": float(c.pro_latitude) if c.pro_latitude is not None else None,
        "longitude": float(c.pro_longitude) if c.pro_longitude is not None else None,
    }
    if docs is not None:
        data["documents"] = [serialize_document(d) for d in docs]
        data["verification"] = verification(c, docs)
    if admin:
        data["client"] = {"id": c.id, "name": c.name, "phone": c.phone, "email": c.email}
    return data


class ProAccountService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _client(self, client_id: UUID | None) -> SalesClient:
        c = await self.session.get(SalesClient, client_id) if client_id else None
        if c is None:
            raise NotFoundError("Client introuvable.")
        return c

    # --- client -------------------------------------------------------------------

    async def _docs(self, client_id: UUID) -> list[ProDocument]:
        return list(await self.session.scalars(
            select(ProDocument).where(ProDocument.client_id == client_id).order_by(ProDocument.created_at)
        ))

    async def _serialize(self, c: SalesClient, *, admin: bool = False) -> dict:
        return serialize_pro(c, admin=admin, docs=await self._docs(c.id))

    async def mine(self, user: User) -> dict:
        return await self._serialize(await self._client(user.client_id))

    @staticmethod
    def _editable(c: SalesClient) -> None:
        if c.pro_status == "pending":
            raise BusinessRuleError("Demande en cours d'examen : les justificatifs ne peuvent plus être modifiés.")
        if c.pro_status == "approved":
            raise BusinessRuleError("Votre compte pro est déjà vérifié.")

    async def add_documents(self, user: User, kind: str, files: list[UploadFile]) -> dict:
        c = await self._client(user.client_id)
        self._editable(c)
        if kind not in DOC_KINDS:
            raise BusinessRuleError("Type de justificatif inconnu.")
        if not files:
            raise BusinessRuleError("Aucun fichier reçu.")
        existing = [d for d in await self._docs(c.id) if d.kind == kind]
        if len(existing) + len(files) > MAX_DOCS[kind]:
            raise BusinessRuleError(f"{DOC_KINDS[kind]} : {MAX_DOCS[kind]} fichiers au maximum.")
        prepared: list[tuple[bytes, str]] = []
        for f in files:
            raw = await f.read()
            if raw[:5] == b"%PDF-":
                if kind != "id_card":
                    raise BusinessRuleError("Photos du local : envoyez des images (JPEG, PNG, HEIC…).")
                if len(raw) > MAX_UPLOAD_BYTES:
                    raise BusinessRuleError("PDF trop volumineux (10 Mo maximum).")
                prepared.append((raw, "application/pdf"))
            else:
                # Ré-encodée en JPEG : supprime les métadonnées (EXIF, position GPS de l'appareil).
                img = await run_in_threadpool(process_image, raw)
                prepared.append((img.data, "image/jpeg"))
        uploaded: list[str] = []
        try:
            for data, ctype in prepared:
                did = uuid.uuid4()
                key = f"pro-documents/{c.id}/{did}.{'pdf' if ctype == 'application/pdf' else 'jpg'}"
                await storage.put_object(key, data, ctype, cache_control=PRIVATE_CACHE)
                uploaded.append(key)
                self.session.add(ProDocument(id=did, client_id=c.id, kind=kind, storage_key=key,
                                             content_type=ctype, size_bytes=len(data)))
            await self.session.commit()
        except BaseException:
            await self.session.rollback()
            await storage.delete_objects(uploaded)
            raise
        return await self._serialize(c)

    async def delete_document(self, user: User, doc_id: UUID) -> dict:
        c = await self._client(user.client_id)
        self._editable(c)
        doc = await self.session.get(ProDocument, doc_id)
        if doc is None or doc.client_id != c.id:
            raise NotFoundError("Justificatif introuvable.")
        key = doc.storage_key
        await self.session.delete(doc)
        await self.session.commit()
        await storage.delete_objects([key])
        return await self._serialize(c)

    async def document_file(self, doc_id: UUID, *, client_id: UUID | None) -> tuple[bytes, str]:
        """Contenu d'un justificatif : `client_id` = propriétaire exigé (None = admin)."""
        doc = await self.session.get(ProDocument, doc_id)
        if doc is None or (client_id is not None and doc.client_id != client_id):
            raise NotFoundError("Justificatif introuvable.")
        data, _ = await storage.get_object(doc.storage_key)
        return data, doc.content_type

    async def request(self, user: User, data: dict) -> dict:
        c = await self._client(user.client_id)
        if c.pro_status == "approved":
            raise BusinessRuleError("Votre compte est déjà un compte pro.")
        if c.pro_status == "pending":
            raise BusinessRuleError("Votre demande est déjà en cours d'examen.")
        if data["type"] not in PRO_TYPES:
            raise BusinessRuleError("Type d'activité inconnu.")
        fleet = data.get("fleet_size")
        if data["type"] in ("fleet_vtc", "fleet_taxi", "company") and not fleet:
            raise BusinessRuleError("Indiquez le nombre de véhicules de votre flotte.")
        address = (data.get("address") or "").strip()
        lat, lng = data.get("latitude"), data.get("longitude")
        if len(address) < 5:
            raise BusinessRuleError("Décrivez l'emplacement de votre local (quartier, rue, repère).")
        if lat is None or lng is None:
            raise BusinessRuleError("Placez votre local sur la carte.")
        if not (CI_BOUNDS["lat"][0] <= lat <= CI_BOUNDS["lat"][1] and CI_BOUNDS["lng"][0] <= lng <= CI_BOUNDS["lng"][1]):
            raise BusinessRuleError("La position du local doit se trouver en Côte d'Ivoire.")
        docs = await self._docs(c.id)
        if not any(d.kind == "id_card" for d in docs):
            raise BusinessRuleError("Ajoutez la pièce d'identité du gérant.")
        if not any(d.kind == "premises" for d in docs):
            raise BusinessRuleError("Ajoutez au moins une photo de votre local ou de votre flotte.")
        c.pro_type = data["type"]
        c.pro_company = data["company"].strip()
        c.pro_rccm = (data.get("rccm") or "").strip() or None
        c.pro_city = (data.get("city") or "").strip() or None
        c.pro_fleet_size = fleet
        c.pro_message = (data.get("message") or "").strip() or None
        c.pro_address = address
        c.pro_latitude = Decimal(str(round(lat, 6)))
        c.pro_longitude = Decimal(str(round(lng, 6)))
        c.pro_status = "pending"
        c.pro_requested_at = utcnow()
        c.pro_reviewed_at = None
        c.pro_admin_note = None
        lines = [f"Demande de compte pro — {PRO_TYPES[c.pro_type]} : {c.pro_company}"]
        if c.pro_fleet_size:
            lines.append(f"Flotte : {c.pro_fleet_size} véhicule{'s' if c.pro_fleet_size > 1 else ''}")
        if c.pro_city:
            lines.append(f"Ville : {c.pro_city}")
        if c.pro_rccm:
            lines.append(f"RCCM : {c.pro_rccm}")
        lines.append(f"Local : {address} — https://www.openstreetmap.org/?mlat={lat:.6f}&mlon={lng:.6f}#map=18/{lat:.6f}/{lng:.6f}")
        n_id = sum(1 for d in docs if d.kind == "id_card")
        n_ph = sum(1 for d in docs if d.kind == "premises")
        lines.append(f"Justificatifs : pièce d'identité ({n_id} fichier{'s' if n_id > 1 else ''}), "
                     f"{n_ph} photo{'s' if n_ph > 1 else ''} du local / de la flotte")
        if c.pro_message:
            lines.append(c.pro_message)
        await post_message(self.session, c.id, "\n".join(lines), role="client", sender_id=user.id)
        await self.session.commit()
        return serialize_pro(c, docs=docs)

    # --- admin --------------------------------------------------------------------

    async def admin_list(self, status: str | None) -> dict:
        stmt = select(SalesClient).where(SalesClient.pro_status != "none")
        if status:
            stmt = stmt.where(SalesClient.pro_status == status)
        rows = list(await self.session.scalars(
            stmt.order_by(SalesClient.pro_requested_at.desc().nulls_last())
        ))
        counts = dict((await self.session.execute(
            select(SalesClient.pro_status, func.count()).group_by(SalesClient.pro_status)
        )).all())
        docs: dict[UUID, list[ProDocument]] = {}
        if rows:
            for d in await self.session.scalars(
                select(ProDocument).where(ProDocument.client_id.in_([c.id for c in rows]))
                .order_by(ProDocument.created_at)
            ):
                docs.setdefault(d.client_id, []).append(d)
        return {
            "items": [serialize_pro(c, admin=True, docs=docs.get(c.id, [])) for c in rows],
            "counts": {k: counts.get(k, 0) for k in ("pending", "approved", "rejected")},
        }

    async def decide(self, admin: User, client_id: UUID, status: str, note: str | None) -> dict:
        c = await self._client(client_id)
        note = (note or "").strip() or None
        if status == "approved":
            if c.pro_status == "approved":
                raise BusinessRuleError("Ce client est déjà pro.")
            if not c.pro_type:
                raise BusinessRuleError("Aucune demande de compte pro pour ce client.")
            if not verification(c, await self._docs(c.id))["complete"]:
                raise BusinessRuleError(
                    "Vérification incomplète : il manque la pièce d'identité, une photo du local "
                    "ou la position du local. Refusez la demande en indiquant ce qu'il faut fournir."
                )
            body = ("Votre compte pro est activé ✅ Les prix par quantité s'affichent désormais sur les fiches "
                    "pièces et sont appliqués automatiquement dans votre panier.")
        elif status == "rejected":
            if c.pro_status != "pending":
                raise BusinessRuleError("Seule une demande en cours peut être refusée.")
            if not note:
                raise BusinessRuleError("Indiquez le motif du refus.")
            body = f"Votre demande de compte pro n'a pas été retenue. Motif : {note}"
        elif status == "none":
            if c.pro_status != "approved":
                raise BusinessRuleError("Ce client n'est pas pro.")
            body = "Votre compte pro a été désactivé : les prix publics s'appliquent de nouveau."
            if note:
                body += f" Motif : {note}"
        else:
            raise BusinessRuleError("Décision inconnue.")
        c.pro_status = status
        c.pro_admin_note = note
        c.pro_reviewed_at = utcnow()
        await post_message(self.session, c.id, body, role="admin", sender_id=admin.id)
        await self.session.commit()
        return await self._serialize(c, admin=True)

    async def pending_count(self) -> int:
        return await self.session.scalar(
            select(func.count()).select_from(SalesClient).where(SalesClient.pro_status == "pending")
        ) or 0
