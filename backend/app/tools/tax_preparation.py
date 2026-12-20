# 세무 도구의 검증 입력과 실행 권한을 정의하고 실제 처리는 업무 서비스에 맡긴다.
from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.tax.contracts import Check, PreparationAction, PreparationEvent
from app.tax.handoff import TaxHandoff
from app.tax.service import TaxService
from app.tools.contracts import Input, PeriodInput, Result, ToolContext, ToolDefinition


class TaxValidation(BaseModel):
    tax_type: str
    coverage: tuple[str, ...]
    status: str
    source_digest: str
    checks: tuple[Check, ...]
    next_path: str


def definition(service: TaxService) -> ToolDefinition:
    def handler(context: ToolContext, raw: BaseModel) -> BaseModel:
        period = PeriodInput.model_validate(raw)
        source = service.validate_for_agent(context.principal, context.company_id, period.period_id)
        return Result[TaxValidation](
            as_of=date.today(),
            warnings=["세무사 검토자료 준비용입니다."],
            data=TaxValidation(
                tax_type=source.period.tax_type,
                coverage=tuple(s.title for s in source.sheets),
                status=source.status,
                source_digest=source.source_digest,
                checks=source.checks,
                next_path=f"/tax-preparation?period={period.period_id}",
            ),
        )

    return ToolDefinition(
        "tax.preparation.validate",
        "선택한 세무 기간의 검토 항목과 검토자료 준비 화면을 조회합니다.",
        "tax.read",
        PeriodInput,
        Result[TaxValidation],
        handler,
    )


class TaxPackageInput(Input):
    period_id: UUID
    expected_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    format: Literal["CSV", "XLSX", "PDF"]
    idempotency_key: str = Field(min_length=1, max_length=100)


def package_definition(handoff: TaxHandoff) -> ToolDefinition:
    def handler(context: ToolContext, raw: BaseModel) -> BaseModel:
        command = TaxPackageInput.model_validate(raw)
        event = handoff.record(
            context.principal,
            context.company_id,
            command.period_id,
            PreparationAction(expected_digest=command.expected_digest, format=command.format),
            command.idempotency_key,
            via_agent=True,
        )
        return Result[PreparationEvent](as_of=event.created_at.date(), data=event)

    return ToolDefinition(
        "tax.preparation.package.create",
        "사람이 확인한 요청으로 검토가 기록된 세무 원천의 검토자료를 생성합니다.",
        "tax.read",
        TaxPackageInput,
        Result[PreparationEvent],
        handler,
        tool_class="COMMAND",
        side_effect_level="REPORT",
    )
