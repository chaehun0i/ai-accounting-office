"""회사의 인증 문맥으로만 재고를 조회·기록한다."""

from datetime import date
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Response

from app.accounting.api.router import Actor, CompanyScope, Container
from app.contracts.errors import DatabaseUnavailable
from app.finance.settlements.api.router import Key
from app.identity.auth.api.dependencies import csrf
from app.inventory.contracts import (
    ConversionInput,
    CountInput,
    CountReview,
    Entry,
    Location,
    Product,
    ReturnInput,
    TransferApproval,
    TransferInput,
)
from app.inventory.service import InventoryService

router = APIRouter(tags=["Inventory"])


def inventory(container: Container) -> InventoryService:
    if container.inventory is None:
        raise DatabaseUnavailable()
    return container.inventory


Service = Annotated[InventoryService, Depends(inventory)]


@router.get("/inventory/items")
def items(actor: Actor, company_id: CompanyScope, service: Service) -> list[dict[str, Any]]:
    return service.masters(actor, company_id, True)


@router.get("/warehouses")
def locations(actor: Actor, company_id: CompanyScope, service: Service) -> list[dict[str, Any]]:
    return service.masters(actor, company_id, False)


@router.post("/inventory/items", status_code=201, dependencies=[Depends(csrf)])
def item(
    payload: Product, key: Key, actor: Actor, company_id: CompanyScope, service: Service
) -> dict[str, Any]:
    return service.register(actor, company_id, key, payload)


@router.post("/warehouses", status_code=201, dependencies=[Depends(csrf)])
def location(
    payload: Location, key: Key, actor: Actor, company_id: CompanyScope, service: Service
) -> dict[str, Any]:
    return service.register(actor, company_id, key, payload)


@router.post("/inventory/movements", status_code=201, dependencies=[Depends(csrf)])
def move(
    payload: Entry, key: Key, actor: Actor, company_id: CompanyScope, service: Service
) -> dict[str, Any]:
    return service.move(actor, company_id, key, payload)


@router.get("/inventory/valuation")
def report(
    start: date, end: date, actor: Actor, company_id: CompanyScope, service: Service
) -> dict[str, Any]:
    return service.report(actor, company_id, start, end)


@router.get("/inventory/valuation/download")
def download(
    start: date,
    end: date,
    expected_digest: str,
    format: Literal["PDF", "XLSX", "CSV"],
    actor: Actor,
    company_id: CompanyScope,
    service: Service,
) -> Response:
    data, mime, ext = service.download(actor, company_id, start, end, expected_digest, format)
    return Response(
        data,
        media_type=mime,
        headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": f'attachment; filename="inventory-{end}.{ext}"',
        },
    )


@router.get("/inventory/transfers")
def transfers(actor: Actor, company_id: CompanyScope, service: Service) -> list[dict[str, Any]]:
    return service.transfers(actor, company_id)


@router.post("/inventory/transfers", status_code=201, dependencies=[Depends(csrf)])
def transfer(
    payload: TransferInput, key: Key, actor: Actor, company_id: CompanyScope, service: Service
) -> dict[str, Any]:
    return service.request_transfer(actor, company_id, key, payload)


@router.post("/inventory/transfers/{resource}/approve", dependencies=[Depends(csrf)])
def approve_transfer(
    resource: UUID,
    payload: TransferApproval,
    key: Key,
    actor: Actor,
    company_id: CompanyScope,
    service: Service,
) -> dict[str, Any]:
    return service.approve_transfer(actor, company_id, resource, payload.expected_version, key)


@router.post("/inventory/uom-conversions", status_code=201, dependencies=[Depends(csrf)])
def conversion(
    payload: ConversionInput, key: Key, actor: Actor, company_id: CompanyScope, service: Service
) -> dict[str, Any]:
    return service.register_conversion(actor, company_id, key, payload)


@router.get("/inventory-counts")
def counts(actor: Actor, company_id: CompanyScope, service: Service) -> list[dict[str, Any]]:
    return service.counts(actor, company_id)


@router.post("/inventory-counts", status_code=201, dependencies=[Depends(csrf)])
def count(
    payload: CountInput, key: Key, actor: Actor, company_id: CompanyScope, service: Service
) -> dict[str, Any]:
    return service.request_count(actor, company_id, key, payload)


@router.post("/inventory-counts/{resource}/approve", dependencies=[Depends(csrf)])
def approve_count(
    resource: UUID,
    payload: CountReview,
    key: Key,
    actor: Actor,
    company_id: CompanyScope,
    service: Service,
) -> dict[str, Any]:
    return service.review_count(
        actor, company_id, resource, payload.expected_version, payload.expense_account_id, key
    )


@router.post("/inventory/returns", status_code=201, dependencies=[Depends(csrf)])
def return_stock(
    payload: ReturnInput, key: Key, actor: Actor, company_id: CompanyScope, service: Service
) -> dict[str, Any]:
    return service.return_stock(actor, company_id, key, payload)
