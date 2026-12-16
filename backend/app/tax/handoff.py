# 세무사 전달 자료에 검토한 원천과 근거를 포함해 생성 시점의 값을 추적한다.
from datetime import datetime
from hashlib import sha256
from uuid import UUID, uuid4

from sqlalchemy import select

from app.companies.application.service import require_company
from app.contracts.access_errors import (
    InvalidInput,
    ResourceNotFound,
    StateConflict,
)
from app.core.digests import digest
from app.identity.users.domain.entities import Principal
from app.reporting.center.render import ReportDocument, render
from app.storage.domain.contracts import ObjectStorage, StorageUnavailable
from app.storage.infrastructure.models import StorageObjectModel
from app.tax.contracts import (
    Preparation,
    PreparationAction,
    PreparationEvent,
    ToolTrace,
    Vat,
    Withholding,
)
from app.tax.models import TaxPreparationEventModel as Event
from app.tax.models import TaxToolTraceModel
from app.tax.service import TaxService


def document(
    source: Preparation, company: UUID, generated_at: datetime, review: Event
) -> ReportDocument:
    rows: list[tuple[str, ...]] = []
    for fact in source.vat_items:
        rows.extend(
            (
                ("VAT", str(fact.id), f"{fact.direction} · {fact.tax_category}"),
                ("공급가액 / 세액", str(fact.supply_amount), str(fact.tax_amount)),
                ("매입 공제 상태", fact.deductible_status, ""),
                *provenance(fact),
            )
        )
    for payment in source.withholding_items:
        rows.extend(
            (
                ("지급", str(payment.id), f"{payment.income_type} · {payment.payment_date}"),
                ("총지급 / 순지급", str(payment.gross_amount), str(payment.net_amount)),
                ("원천세 / 지방세", str(payment.withholding_tax), str(payment.local_tax)),
                *provenance(payment),
            )
        )
    summary = (
        (
            ("매출 공급가액 / 세액", str(source.sales_supply), str(source.output_tax)),
            ("매입 공급가액 / 전체 세액", str(source.purchase_supply), str(source.purchase_tax)),
            ("공제대상 매입세액", str(source.deductible_input_tax), ""),
        )
        if source.period.tax_type == "VAT"
        else (
            ("원천세 합계", str(source.withholding_tax), ""),
            ("지방세 합계", str(source.local_tax), ""),
            ("순지급 합계", str(source.net_payments), ""),
        )
    )
    return ReportDocument(
        metadata=(
            ("용도", "세무신고용 확정 서식이 아닌 검토자료"),
            ("회사", str(company)),
            ("세무 기간 ID", str(source.period.id)),
            ("기간", f"{source.period.period_start} ~ {source.period.period_end}"),
            ("유형", source.period.tax_type),
            ("검증 상태", source.status),
            ("원천 digest", source.source_digest),
            ("검토 기록", str(review.id)),
            ("검토자", str(review.actor_id)),
            ("생성 시점", generated_at.isoformat()),
        ),
        columns=("항목", "원천 / 값", "상태 / 값"),
        rows=(
            *summary,
            *rows,
            *(("세무 프로필", str(profile), "") for profile in source.profile_ids),
            *((check.code, str(check.source_id or ""), check.severity) for check in source.checks),
        ),
    )


def provenance(fact: Vat | Withholding) -> tuple[tuple[str, ...], ...]:
    return (
        ("거래", str(fact.transaction_id), f"version {fact.transaction_version}"),
        ("증빙", str(fact.evidence_id or ""), f"fact revision {fact.revision}"),
        ("거래 digest", fact.source_digest, ""),
    )


class TaxHandoff:
    def __init__(self, tax: TaxService, storage: ObjectStorage) -> None:
        self.tax = tax
        self.storage = storage

    def history(
        self, actor: Principal, company: UUID, period: UUID
    ) -> tuple[PreparationEvent, ...]:
        with self.tax.factory() as uow:
            require_company(uow, actor, company, "tax.read")
            return tuple(
                PreparationEvent.model_validate(row)
                for row in uow.session.scalars(
                    select(Event)
                    .where(Event.company_id == company, Event.period_id == period)
                    .order_by(Event.created_at.desc(), Event.id.desc())
                    .limit(100)
                )
            )

    def traces(self, actor: Principal, company: UUID, period: UUID) -> tuple[ToolTrace, ...]:
        with self.tax.factory() as uow:
            require_company(uow, actor, company, "tax.read")
            return tuple(
                ToolTrace.model_validate(row)
                for row in uow.session.scalars(
                    select(TaxToolTraceModel)
                    .where(
                        TaxToolTraceModel.company_id == company,
                        TaxToolTraceModel.period_id == period,
                    )
                    .order_by(TaxToolTraceModel.created_at.desc(), TaxToolTraceModel.id.desc())
                    .limit(100)
                )
            )

    def record(
        self,
        actor: Principal,
        company: UUID,
        period: UUID,
        payload: PreparationAction,
        key: str,
        *,
        via_agent: bool = False,
    ) -> PreparationEvent:
        if not key.strip() or len(key) > 100:
            raise InvalidInput()
        fingerprint = digest((str(period), payload.model_dump(mode="json")))
        if via_agent:
            if payload.format is None:
                raise InvalidInput()
            fingerprint = digest(("tax.preparation.package.create", fingerprint))
        storage_key = None
        try:
            with self.tax.factory() as uow:
                require_company(uow, actor, company, "tax.read")
                if payload.format is None:
                    require_company(uow, actor, company, "tax.treatment.approve")
                uow.tax.lock(company)
                old = uow.session.scalar(
                    select(Event).where(
                        Event.company_id == company,
                        Event.actor_id == actor.user_id,
                        Event.idempotency_key == key,
                    )
                )
                if old is not None:
                    if old.fingerprint != fingerprint:
                        raise StateConflict()
                    return PreparationEvent.model_validate(old)
                source = self.tax.preparation_in(uow, company, period)
                # 검토 후 원천이 바뀌면 같은 기간이라도 이전 검토를 새 자료에 적용할 수 없다.
                if source.source_digest != payload.expected_digest:
                    raise StateConflict()
                # 출력 형식이 없으면 독립 검토 요청이다. 원천 작성자의 자기 검토는 차단한다.
                if payload.format is None and any(
                    fact.created_by == actor.user_id
                    for fact in (*source.vat_items, *source.withholding_items)
                ):
                    raise StateConflict()
                now = uow.now()
                event = Event(
                    id=uuid4(),
                    company_id=company,
                    period_id=period,
                    actor_id=actor.user_id,
                    source_digest=source.source_digest,
                    idempotency_key=key,
                    fingerprint=fingerprint,
                    created_at=now,
                    format=payload.format,
                )
                if payload.format is not None:
                    review = uow.session.scalar(
                        select(Event)
                        .where(
                            Event.company_id == company,
                            Event.period_id == period,
                            Event.source_digest == source.source_digest,
                            Event.format.is_(None),
                        )
                        .order_by(Event.created_at.desc(), Event.id.desc())
                        .limit(1)
                    )
                    if review is None or not source.package_source_valid:
                        raise StateConflict()
                    content, mime, extension = render(
                        document(source, company, now, review), payload.format
                    )
                    if (
                        self.tax.preparation_in(uow, company, period).source_digest
                        != source.source_digest
                    ):
                        raise StateConflict()
                    if len(content) > 2_000_000:
                        raise InvalidInput()
                    storage_key = self.storage.put(company, content)
                    checksum = sha256(content).hexdigest()
                    stored = uow.tax.add(
                        StorageObjectModel(
                            id=uuid4(),
                            company_id=company,
                            storage_provider="LOCAL",
                            storage_key=storage_key,
                            original_filename=f"tax_review_{event.id.hex}.{extension}",
                            content_type=mime,
                            size_bytes=len(content),
                            sha256=checksum,
                            status="AVAILABLE",
                            created_by=actor.user_id,
                            created_at=now,
                        )
                    )
                    event.storage_object_id = stored.id
                    event.file_sha256 = checksum
                uow.tax.add(event)
                if via_agent:
                    uow.tax.add(
                        TaxToolTraceModel(
                            id=uuid4(),
                            company_id=company,
                            period_id=period,
                            actor_id=actor.user_id,
                            source_digest=event.source_digest,
                            created_at=now,
                            package_id=event.id,
                            tool_code="tax.preparation.package.create",
                        )
                    )
                return PreparationEvent.model_validate(event)
        except Exception:
            if storage_key is not None:
                self.storage.delete(company, storage_key)
            raise

    def download(self, actor: Principal, company: UUID, event_id: UUID) -> tuple[bytes, str, str]:
        with self.tax.factory() as uow:
            require_company(uow, actor, company, "tax.read")
            event = uow.tax.get(Event, company, event_id)
            if event is None or event.storage_object_id is None:
                raise ResourceNotFound()
            stored = uow.tax.get(StorageObjectModel, company, event.storage_object_id)
            if stored is None or stored.status != "AVAILABLE":
                raise ResourceNotFound()
            data = self.storage.read(company, stored.storage_key)
            # 현재 원천으로 다시 만들지 않고 생성 당시 파일의 길이와 해시를 대조한다.
            if len(data) != stored.size_bytes or sha256(data).hexdigest() != event.file_sha256:
                raise StorageUnavailable()
            return data, stored.content_type, stored.original_filename
