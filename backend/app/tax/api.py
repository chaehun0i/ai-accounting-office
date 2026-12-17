# 세무 프로필과 대상 기간을 선택하고 원천 등록 및 검토자료 생성을 요청한다.
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response

from app.accounting.api.router import Actor, CompanyScope, Container
from app.contracts.errors import DatabaseUnavailable
from app.finance.settlements.api.router import Key
from app.identity.auth.api.dependencies import csrf
from app.tax.contracts import (
    Period,
    PeriodCreate,
    Preparation,
    PreparationAction,
    PreparationEvent,
    Profile,
    ProfileCreate,
    ToolTrace,
    Vat,
    VatRequest,
    Withholding,
    WithholdingRequest,
)
from app.tax.handoff import TaxHandoff
from app.tax.service import TaxService

router = APIRouter(prefix="/tax", tags=["세무 신고자료 준비"])


def tax(container: Container) -> TaxService:
    if container.tax is None:
        raise DatabaseUnavailable()
    return container.tax


Service = Annotated[TaxService, Depends(tax)]


@router.get("/profiles", response_model=tuple[Profile, ...])
def profiles(actor: Actor, company_id: CompanyScope, service: Service) -> tuple[Profile, ...]:
    return service.profiles(actor, company_id)


@router.post("/profiles", response_model=Profile, status_code=201, dependencies=[Depends(csrf)])
def profile(
    payload: ProfileCreate, actor: Actor, company_id: CompanyScope, service: Service, key: Key
) -> Profile:
    return service.create_profile(actor, company_id, payload, key)


@router.get("/periods", response_model=tuple[Period, ...])
def periods(actor: Actor, company_id: CompanyScope, service: Service) -> tuple[Period, ...]:
    return service.periods(actor, company_id)


@router.post("/periods", response_model=Period, status_code=201, dependencies=[Depends(csrf)])
def period(
    payload: PeriodCreate, actor: Actor, company_id: CompanyScope, service: Service, key: Key
) -> Period:
    return service.create_period(actor, company_id, payload, key)


@router.post(
    "/periods/{period_id}/vat", response_model=Vat, status_code=201, dependencies=[Depends(csrf)]
)
def vat(
    period_id: UUID,
    payload: VatRequest,
    actor: Actor,
    company_id: CompanyScope,
    service: Service,
    key: Key,
) -> Vat:
    return service.record_vat(actor, company_id, period_id, payload, key)


@router.post(
    "/periods/{period_id}/withholding",
    response_model=Withholding,
    status_code=201,
    dependencies=[Depends(csrf)],
)
def withholding(
    period_id: UUID,
    payload: WithholdingRequest,
    actor: Actor,
    company_id: CompanyScope,
    service: Service,
    key: Key,
) -> Withholding:
    return service.record_withholding(actor, company_id, period_id, payload, key)


@router.get("/periods/{period_id}/preparation", response_model=Preparation)
def preparation(
    period_id: UUID, actor: Actor, company_id: CompanyScope, service: Service
) -> Preparation:
    return service.preparation(actor, company_id, period_id)


@router.get("/periods/{period_id}/asset-periods")
def asset_periods(
    period_id: UUID, actor: Actor, company_id: CompanyScope, service: Service
) -> list[dict[str, object]]:
    return service.asset_periods(actor, company_id, period_id)


def handoff(container: Container) -> TaxHandoff:
    if container.report_center is None:
        raise DatabaseUnavailable()
    return TaxHandoff(tax(container), container.report_center.storage)


Handoff = Annotated[TaxHandoff, Depends(handoff)]


@router.get("/periods/{period_id}/preparation/traces")
def traces(
    period_id: UUID, actor: Actor, company_id: CompanyScope, service: Handoff
) -> tuple[ToolTrace, ...]:
    return service.traces(actor, company_id, period_id)


@router.get("/periods/{period_id}/preparation/events", response_model=tuple[PreparationEvent, ...])
def events(
    period_id: UUID, actor: Actor, company_id: CompanyScope, service: Handoff
) -> tuple[PreparationEvent, ...]:
    return service.history(actor, company_id, period_id)


@router.post(
    "/periods/{period_id}/preparation/events",
    response_model=PreparationEvent,
    status_code=201,
    dependencies=[Depends(csrf)],
)
def record_event(
    period_id: UUID,
    payload: PreparationAction,
    actor: Actor,
    company_id: CompanyScope,
    service: Handoff,
    key: Key,
) -> PreparationEvent:
    return service.record(actor, company_id, period_id, payload, key)


@router.get("/preparation/packages/{event_id}/download")
def download(event_id: UUID, actor: Actor, company_id: CompanyScope, service: Handoff) -> Response:
    content, mime, filename = service.download(actor, company_id, event_id)
    return Response(
        content,
        media_type=mime,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )
