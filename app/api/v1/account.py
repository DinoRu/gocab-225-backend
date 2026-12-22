"""« Mon compte » des clients boutique : profil, sécurité, véhicules, adresses de livraison."""
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Response, UploadFile, status
from fastapi.responses import RedirectResponse

from app.api.auth_deps import ClientUser
from app.api.deps import SessionDep
from app.schemas.account import (
    AccountDeletion, AddressInput, AddressRead, PasswordChange, ProfileRead, ProfileUpdate, ProRequest, VehicleInput, VehicleRead,
)
from app.services.pro_accounts import ProAccountService
from app.core.config import settings
from app.services.account import AccountService

router = APIRouter(prefix="/shop/profile", tags=["boutique — mon compte"])
# Images (photo de profil, photos de véhicules) : URL stables, sans authentification,
# utilisables dans <img src>. Les identifiants sont des UUID aléatoires (non devinables).
media_router = APIRouter(prefix="/shop/media", tags=["boutique — mon compte"])


def get_service(session: SessionDep) -> AccountService:
    return AccountService(session)


ServiceDep = Annotated[AccountService, Depends(get_service)]


@router.get("", response_model=ProfileRead)
async def get_profile(service: ServiceDep, user: ClientUser):
    return await service.profile(user)


@router.put("", response_model=ProfileRead)
async def update_profile(payload: ProfileUpdate, service: ServiceDep, user: ClientUser):
    return await service.update_profile(user, payload.model_dump(exclude_unset=True))


@router.post("/avatar", response_model=ProfileRead)
async def upload_avatar(
    service: ServiceDep, user: ClientUser,
    file: Annotated[UploadFile, File(description="Image (JPEG, PNG, WEBP, HEIC…)")],
):
    """Photo de profil : recadrée au carré et redimensionnée."""
    return await service.set_avatar(user, file)


@router.delete("/avatar", response_model=ProfileRead)
async def delete_avatar(service: ServiceDep, user: ClientUser):
    return await service.remove_avatar(user)


@router.post("/password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(payload: PasswordChange, service: ServiceDep, user: ClientUser):
    """Change le mot de passe ; les sessions ouvertes sur d'autres appareils sont fermées."""
    await service.change_password(user, payload.current_password, payload.new_password)


# --- Compte pro -------------------------------------------------------------------

@router.post("/delete", status_code=status.HTTP_204_NO_CONTENT)
async def delete_account(payload: AccountDeletion, service: ServiceDep, user: ClientUser):
    """Supprime le compte du client (mot de passe exigé) ; commandes et factures sont conservées."""
    await service.delete_account(user, payload.password)


@router.get("/pro")
async def get_pro(session: SessionDep, user: ClientUser):
    return await ProAccountService(session).mine(user)


@router.post("/pro")
async def request_pro(payload: ProRequest, session: SessionDep, user: ClientUser):
    """Demande de compte pro (garage, flotte…) : examinée par le vendeur, réponse dans la messagerie."""
    return await ProAccountService(session).request(user, payload.model_dump())


@router.post("/pro/documents", status_code=status.HTTP_201_CREATED)
async def add_pro_documents(
    session: SessionDep, user: ClientUser,
    kind: Annotated[Literal["id_card", "premises"], Form(description="id_card : pièce d'identité du gérant ; premises : photo du local / de la flotte")],
    files: Annotated[list[UploadFile], File(description="Images (JPEG, PNG, HEIC…) ; PDF accepté pour la pièce d'identité")],
):
    """Ajoute des justificatifs à la demande de compte pro (avant envoi, ou après un refus)."""
    return await ProAccountService(session).add_documents(user, kind, files)


@router.delete("/pro/documents/{doc_id}")
async def delete_pro_document(doc_id: UUID, session: SessionDep, user: ClientUser):
    return await ProAccountService(session).delete_document(user, doc_id)


@router.get("/pro/documents/{doc_id}/file", response_class=Response)
async def pro_document_file(doc_id: UUID, session: SessionDep, user: ClientUser):
    """Contenu d'un de MES justificatifs (privé : jamais d'URL publique)."""
    data, ctype = await ProAccountService(session).document_file(doc_id, client_id=user.client_id)
    return Response(data, media_type=ctype, headers={"Cache-Control": "private, no-store"})


# --- Mon garage -----------------------------------------------------------------

@router.get("/vehicle-options")
async def vehicle_options(service: ServiceDep, _user: ClientUser):
    """Marques et modèles connus, pour enregistrer un véhicule."""
    return await service.vehicle_options()


@router.get("/vehicles", response_model=list[VehicleRead])
async def list_vehicles(service: ServiceDep, user: ClientUser):
    return await service.list_vehicles(user)


@router.post("/vehicles", response_model=list[VehicleRead], status_code=status.HTTP_201_CREATED)
async def add_vehicle(payload: VehicleInput, service: ServiceDep, user: ClientUser):
    return await service.save_vehicle(user, payload.model_dump())


@router.put("/vehicles/{vehicle_id}", response_model=list[VehicleRead])
async def update_vehicle(vehicle_id: UUID, payload: VehicleInput, service: ServiceDep, user: ClientUser):
    return await service.save_vehicle(user, payload.model_dump(), vehicle_id)


@router.post("/vehicles/{vehicle_id}/default", response_model=list[VehicleRead])
async def default_vehicle(vehicle_id: UUID, service: ServiceDep, user: ClientUser):
    return await service.set_default_vehicle(user, vehicle_id)


@router.delete("/vehicles/{vehicle_id}", response_model=list[VehicleRead])
async def delete_vehicle(vehicle_id: UUID, service: ServiceDep, user: ClientUser):
    return await service.delete_vehicle(user, vehicle_id)


@router.post("/vehicles/{vehicle_id}/photos", response_model=list[VehicleRead],
             status_code=status.HTTP_201_CREATED)
async def add_vehicle_photos(
    vehicle_id: UUID, service: ServiceDep, user: ClientUser,
    files: Annotated[list[UploadFile], File(description="Une ou plusieurs images")],
):
    return await service.add_vehicle_photos(user, vehicle_id, files)


@router.delete("/vehicles/{vehicle_id}/photos/{photo_id}", response_model=list[VehicleRead])
async def delete_vehicle_photo(vehicle_id: UUID, photo_id: UUID, service: ServiceDep, user: ClientUser):
    return await service.delete_vehicle_photo(user, vehicle_id, photo_id)


# --- Adresses de livraison --------------------------------------------------------

@router.get("/addresses", response_model=list[AddressRead])
async def list_addresses(service: ServiceDep, user: ClientUser):
    return await service.list_addresses(user)


@router.post("/addresses", response_model=list[AddressRead], status_code=status.HTTP_201_CREATED)
async def add_address(payload: AddressInput, service: ServiceDep, user: ClientUser):
    return await service.save_address(user, payload.model_dump())


@router.put("/addresses/{address_id}", response_model=list[AddressRead])
async def update_address(address_id: UUID, payload: AddressInput, service: ServiceDep, user: ClientUser):
    return await service.save_address(user, payload.model_dump(), address_id)


@router.post("/addresses/{address_id}/default", response_model=list[AddressRead])
async def default_address(address_id: UUID, service: ServiceDep, user: ClientUser):
    return await service.set_default_address(user, address_id)


@router.delete("/addresses/{address_id}", response_model=list[AddressRead])
async def delete_address(address_id: UUID, service: ServiceDep, user: ClientUser):
    return await service.delete_address(user, address_id)


# --- Images -----------------------------------------------------------------------

def _redirect(location: str) -> RedirectResponse:
    max_age = 86400 if settings.S3_PUBLIC_BASE_URL else max(settings.S3_PRESIGN_EXPIRES // 2, 0)
    return RedirectResponse(location, status_code=status.HTTP_307_TEMPORARY_REDIRECT,
                            headers={"Cache-Control": f"private, max-age={max_age}"})


@media_router.get("/avatars/{avatar_id}", status_code=307, response_class=RedirectResponse)
async def get_avatar(avatar_id: UUID, service: ServiceDep):
    return _redirect(await service.avatar_location(avatar_id))


@media_router.get("/vehicle-photos/{photo_id}", status_code=307, response_class=RedirectResponse)
async def get_vehicle_photo(photo_id: UUID, service: ServiceDep):
    return _redirect(await service.vehicle_photo_location(photo_id, thumbnail=False))


@media_router.get("/vehicle-photos/{photo_id}/thumbnail", status_code=307, response_class=RedirectResponse)
async def get_vehicle_photo_thumbnail(photo_id: UUID, service: ServiceDep):
    return _redirect(await service.vehicle_photo_location(photo_id, thumbnail=True))


@media_router.get("/message-photos/{message_id}", status_code=307, response_class=RedirectResponse)
async def get_message_photo(message_id: UUID, session: SessionDep):
    from app.services.messaging import MessagingService
    return _redirect(await MessagingService(session).photo_location(message_id, thumbnail=False))


@media_router.get("/message-photos/{message_id}/thumbnail", status_code=307, response_class=RedirectResponse)
async def get_message_photo_thumbnail(message_id: UUID, session: SessionDep):
    from app.services.messaging import MessagingService
    return _redirect(await MessagingService(session).photo_location(message_id, thumbnail=True))
