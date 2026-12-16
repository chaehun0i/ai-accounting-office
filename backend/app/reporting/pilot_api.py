# 회사와 기간을 기준으로 시범 운영 검사 요청과 검토 결과 조회를 연결한다.
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from app.accounting.api.router import Actor, CompanyScope
from app.contracts.access_errors import InvalidInput
from app.finance.settlements.api.router import Key
from app.identity.auth.api.dependencies import csrf
from app.reporting.center.api import Service as Reports
from app.reporting.equity.api import Service as Equity
from app.reporting.pilot import PilotService
from app.reporting.statement_sets.service import StatementSetService

router = APIRouter(prefix="/accounting-pilot", tags=["회계 Pilot"])


class PilotCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    report_id: UUID | None = None
    request_id: UUID | None = None
    decision: Literal["PASS", "REJECTED"] | None = None
    expected_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    reason: str = Field(min_length=1, max_length=1000)


@router.get("/{period_id}")
def read(
    period_id: UUID,
    actor: Actor,
    company_id: CompanyScope,
    equity: Equity,
    reports: Reports,
    report_id: UUID | None = None,
) -> dict[str, object]:
    return PilotService(StatementSetService(equity.factory), reports).read(
        actor, company_id, period_id, report_id
    )


@router.post("/{period_id}", status_code=201, dependencies=[Depends(csrf)])
def record(
    period_id: UUID,
    payload: PilotCommand,
    actor: Actor,
    company_id: CompanyScope,
    equity: Equity,
    reports: Reports,
    key: Key,
) -> dict[str, object]:
    if (payload.request_id is None) != (payload.decision is None):
        raise InvalidInput()
    return PilotService(StatementSetService(equity.factory), reports).record(
        actor,
        company_id,
        period_id,
        payload.report_id,
        payload.expected_digest,
        payload.request_id,
        payload.decision == "PASS",
        payload.reason,
        key,
    )
