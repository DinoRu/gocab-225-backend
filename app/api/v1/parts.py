from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status

from datetime import date
from app.api.deps import SessionDep
from app.core.pagination import PaginationDep
from app.schemas.common import Page, to_page
from app.schemas.part import PartBulkCreateInput, PartCreate, PartDetail, PartRead, PartUpdate, PartBulkRead
from app.schemas.bulk import BulkResult
from app.services.part import PartService
from app.schemas.part import PartOrderHistoryRow
from app.api.auth_deps import AdminOnly, AnyUser

router = APIRouter(prefix="/parts", tags=["parts"])


def get_service(session: SessionDep) -> PartService:
    return PartService(session)


ServiceDep = Annotated[PartService, Depends(get_service)]

@router.get("", response_model=Page[PartDetail])
async def list_parts(
    service: ServiceDep,
    pagination: PaginationDep,
    _user: AnyUser,
    search: Annotated[str | None, Query(max_length=255)] = None,
    brand_id: Annotated[UUID | None, Query()] = None,
    vehicle_model_id: Annotated[UUID | None, Query()] = None,
    universal: Annotated[bool | None, Query()] = None,   # true = universelles seulement
):
    items, total = await service.list_parts(
        search=search, brand_id=brand_id, vehicle_model_id=vehicle_model_id,
        universal=universal, page=pagination.page, limit=pagination.limit,
    )
    return to_page(items, total=total, page=pagination.page, limit=pagination.limit)

@router.post("", response_model=PartDetail, status_code=status.HTTP_201_CREATED)
async def create_part(payload: PartCreate, service: ServiceDep, _user: AnyUser):
    return await service.create(payload)


@router.get("/next-reference")
async def next_part_reference(session: SessionDep, _user: AnyUser):
    ref = await PartService(session).next_reference()
    return {"reference": ref}


@router.post("/bulk", response_model=BulkResult[PartBulkRead, dict])
async def bulk_create_parts(payload: PartBulkCreateInput, service: ServiceDep, _user: AnyUser, response: Response):
    result = await service.bulk_create(payload.atomic, payload.items)
    s = result["summary"]
    if s["failed"] == 0:
        response.status_code = status.HTTP_201_CREATED
    elif s["committed"]:
        response.status_code = status.HTTP_207_MULTI_STATUS
    else:
        response.status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    return result


@router.get("/{part_id}", response_model=PartDetail)
async def get_part(part_id: UUID, service: ServiceDep, _user: AnyUser):
    return await service.get_detail(part_id)


@router.get("/{part_id}/order-history", response_model=list[PartOrderHistoryRow])
async def part_order_history(
    part_id: UUID,
    service: ServiceDep,
    _user: AdminOnly,
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
    supplier_id: Annotated[UUID | None, Query()] = None,
):
    return await service.order_history(
        part_id, start_date=start_date, end_date=end_date, supplier_id=supplier_id
    )


@router.patch("/{part_id}", response_model=PartDetail)
async def update_part(part_id: UUID, payload: PartUpdate, service: ServiceDep, _user: AdminOnly):
    return await service.update(part_id, payload)


@router.delete("/{part_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_part(part_id: UUID, service: ServiceDep, _user: AdminOnly):
    await service.delete(part_id)