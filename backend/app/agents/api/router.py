"""실행 조회와 재개 API입니다. 사람 응답은 회계 승인이 아닙니다."""

from datetime import date
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from app.accounting.api.router import Actor, CompanyScope, Container
from app.agents.graphs.bookkeeping import HumanDecision
from app.agents.runtime.service import AgentProposalPreview, AgentRuntime
from app.contracts.errors import DatabaseUnavailable
from app.finance.settlements.domain.entities import SettlementPosition
from app.identity.auth.api.dependencies import csrf
from app.jobs.domain.runtime import EventRead, RunRead, StepRead
from app.tax.contracts import PreparationEvent
from app.tools.approved_reports import ApprovedReportInput, ApprovedSetInput
from app.tools.comparatives import ComparisonInput
from app.tools.contracts import Result, ToolContext
from app.tools.reporting import ClosingData
from app.tools.tax_preparation import TaxPackageInput, TaxValidation

router = APIRouter(tags=["회계 제안 실행"])


class StartRun(BaseModel):
    model_config = ConfigDict(extra="forbid")
    transaction_id: UUID


class AskAccounting(BaseModel):
    model_config = ConfigDict(extra="forbid")
    period_id: UUID
    question: str = Field(min_length=1, max_length=500)


class ReviewPeriod(BaseModel):
    model_config = ConfigDict(extra="forbid")
    period_id: UUID


class ConfirmApprovedExport(ApprovedReportInput):
    confirmed: Literal[True]


class ConfirmApprovedSet(ApprovedSetInput):
    confirmed: Literal[True]


class ResumeRun(HumanDecision):
    expected_version: int = Field(ge=1)


def runtime(container: Container) -> AgentRuntime:
    if container.agent_runtime is None:
        raise DatabaseUnavailable()
    return container.agent_runtime


Service = Annotated[AgentRuntime, Depends(runtime)]
Key = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=100)]


@router.post("/agent/runs/bookkeeper", response_model=RunRead, dependencies=[Depends(csrf)])
def start(
    payload: StartRun, actor: Actor, company_id: CompanyScope, key: Key, service: Service
) -> RunRead:
    return service.start(actor, company_id, payload.transaction_id, key)


@router.post("/agent/queries/bookkeeper", response_model=RunRead, dependencies=[Depends(csrf)])
def ask(
    payload: AskAccounting, actor: Actor, company_id: CompanyScope, key: Key, service: Service
) -> RunRead:
    return service.ask(actor, company_id, payload.period_id, payload.question, key)


@router.get("/agent/proposals/closing-submission", response_model=Result[ClosingData])
def closing_submission_proposal(
    period_id: UUID, actor: Actor, company_id: CompanyScope, service: Service
) -> Result[ClosingData]:
    return service.closing_submission_proposal(actor, company_id, period_id)


@router.post("/agent/queries/accounting-team", response_model=RunRead, dependencies=[Depends(csrf)])
def review_period(
    payload: ReviewPeriod, actor: Actor, company_id: CompanyScope, key: Key, service: Service
) -> RunRead:
    return service.review_period(actor, company_id, payload.period_id, key)


@router.post(
    "/agent/queries/comparison-review", response_model=RunRead, dependencies=[Depends(csrf)]
)
def review_comparison(
    payload: ComparisonInput, actor: Actor, company_id: CompanyScope, key: Key, service: Service
) -> RunRead:
    return service.review_comparison(
        actor, company_id, payload.period_id, payload.comparison_period_id, key
    )


@router.post(
    "/agent/actions/approved-comparison-export",
    response_model=RunRead,
    dependencies=[Depends(csrf)],
)
def export_approved_comparison(
    payload: ConfirmApprovedExport,
    actor: Actor,
    company_id: CompanyScope,
    key: Key,
    service: Service,
) -> RunRead:
    return service.export_approved_report(
        actor,
        company_id,
        ApprovedReportInput.model_validate(payload.model_dump(exclude={"confirmed"})),
        key,
    )


@router.post(
    "/agent/actions/approved-set-export", response_model=RunRead, dependencies=[Depends(csrf)]
)
def export_approved_set(
    payload: ConfirmApprovedSet, actor: Actor, company_id: CompanyScope, key: Key, service: Service
) -> RunRead:
    target = ApprovedSetInput.model_validate(payload.model_dump(exclude={"confirmed"}))
    return service.export_approved_report(actor, company_id, target, key)


@router.get("/agent/runs/{run_id}", response_model=RunRead)
def get(run_id: UUID, actor: Actor, company_id: CompanyScope, service: Service) -> RunRead:
    return service.audit.get(actor, company_id, run_id)


@router.get("/agent/runs/{run_id}/proposal", response_model=AgentProposalPreview)
def proposal(
    run_id: UUID, actor: Actor, company_id: CompanyScope, service: Service
) -> AgentProposalPreview:
    return service.preview(actor, company_id, run_id)


@router.get("/agent/runs/{run_id}/steps", response_model=list[StepRead])
def steps(run_id: UUID, actor: Actor, company_id: CompanyScope, service: Service) -> list[StepRead]:
    return service.audit.steps(actor, company_id, run_id)


@router.get("/agent/runs/{run_id}/events", response_model=list[EventRead])
def events(
    run_id: UUID,
    actor: Actor,
    company_id: CompanyScope,
    service: Service,
    after_seq: int = Query(default=0, ge=0),
) -> list[EventRead]:
    return service.audit.events(actor, company_id, run_id, after_seq)


@router.get("/agent/runs/{run_id}/stream")
def stream(
    run_id: UUID,
    actor: Actor,
    company_id: CompanyScope,
    service: Service,
    after_seq: int = Query(default=0, ge=0),
) -> StreamingResponse:
    # 감사 이벤트를 먼저 조회합니다. 전송 실패는 이미 기록된 실행을 변경하지 않습니다.
    values = service.audit.events(actor, company_id, run_id, after_seq)
    return StreamingResponse(
        (
            f"id: {e.event_seq}\nevent: {e.event_type}\ndata: {e.model_dump_json()}\n\n"
            for e in values
        ),
        media_type="text/event-stream",
    )


@router.post("/agent/runs/{run_id}/resume", response_model=RunRead, dependencies=[Depends(csrf)])
def resume(
    run_id: UUID, payload: ResumeRun, actor: Actor, company_id: CompanyScope, service: Service
) -> RunRead:
    return service.resume(
        actor,
        company_id,
        run_id,
        payload.expected_version,
        HumanDecision(decision=payload.decision),
    )


@router.get("/agent/queries/settlements")
def settlements(
    kind: Literal["AR", "AP"], as_of: date, actor: Actor, company_id: CompanyScope, service: Service
) -> Result[list[SettlementPosition]]:
    tool = "finance.list_collections" if kind == "AR" else "finance.list_payments"
    return Result[list[SettlementPosition]].model_validate(
        service.registry.execute(
            tool, {"as_of": as_of.isoformat()}, ToolContext(actor, company_id)
        ).model_dump()
    )


@router.get("/agent/queries/inventory")
def inventory(
    start: date, end: date, actor: Actor, company_id: CompanyScope, service: Service
) -> Result[dict[str, Any]]:
    return Result[dict[str, Any]].model_validate(
        service.registry.execute(
            "inventory.valuation.read",
            {"start": start.isoformat(), "end": end.isoformat()},
            ToolContext(actor, company_id),
        ).model_dump()
    )


@router.get("/agent/queries/tax-preparation", response_model=Result[TaxValidation])
def validate_tax(
    period_id: UUID, actor: Actor, company_id: CompanyScope, service: Service
) -> Result[TaxValidation]:
    return Result[TaxValidation].model_validate(
        service.registry.execute(
            "tax.preparation.validate",
            {"period_id": str(period_id)},
            ToolContext(actor, company_id),
        ).model_dump()
    )


class ConfirmTaxPackage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    period_id: UUID
    expected_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    format: Literal["CSV", "XLSX", "PDF"]
    confirmed: Literal[True]


@router.post(
    "/agent/actions/tax-preparation-package",
    response_model=Result[PreparationEvent],
    dependencies=[Depends(csrf)],
)
def create_tax_package(
    payload: ConfirmTaxPackage, actor: Actor, company_id: CompanyScope, key: Key, service: Service
) -> Result[PreparationEvent]:
    command = TaxPackageInput(**payload.model_dump(exclude={"confirmed"}), idempotency_key=key)
    return Result[PreparationEvent].model_validate(
        service.registry.execute(
            "tax.preparation.package.create",
            command.model_dump(mode="json"),
            ToolContext(actor, company_id, human_confirmed=True),
        ).model_dump()
    )
