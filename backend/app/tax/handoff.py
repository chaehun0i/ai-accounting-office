# 세무사 전달 자료에 검토한 원천과 근거를 포함해 생성 시점의 값을 추적한다.
from hashlib import sha256
from uuid import UUID, uuid4

from sqlalchemy import func, select

from app.companies.application.service import require_company
from app.contracts.access_errors import (
    InvalidInput,
    ResourceNotFound,
    StateConflict,
)
from app.core.digests import digest
from app.identity.users.domain.entities import Principal
from app.reporting.center.render import render
from app.storage.domain.contracts import ObjectStorage, StorageUnavailable
from app.storage.infrastructure.models import StorageObjectModel
from app.tax.asset_source import ASSET_READ
from app.tax.book_source import BOOK_READ, BOOK_TYPES
from app.tax.contracts import (
    PreparationAction,
    PreparationEvent,
    ToolTrace,
)
from app.tax.inventory_source import INVENTORY_READ, INVENTORY_SHEETS, restrict_inventory
from app.tax.models import TaxDownloadModel, TaxPeriodModel, TaxToolTraceModel
from app.tax.models import TaxPreparationEventModel as Event
from app.tax.package import document
from app.tax.payment_evidence import DETAIL_PERMISSIONS
from app.tax.reconciliation_source import READ_SCOPE, SOURCE, restrict_reconciliation
from app.tax.service import TaxService


class TaxHandoff:
    def __init__(self, tax: TaxService, storage: ObjectStorage) -> None:
        self.tax = tax
        self.storage = storage

    def history(
        self, actor: Principal, company: UUID, period: UUID
    ) -> tuple[PreparationEvent, ...]:
        with self.tax.factory() as uow:
            require_company(uow, actor, company, "tax.read")
            downloads = {
                key: (count, last)
                for key, count, last in uow.session.execute(
                    select(
                        TaxDownloadModel.package_id,
                        func.count(),
                        func.max(TaxDownloadModel.created_at),
                    )
                    .where(
                        TaxDownloadModel.company_id == company, TaxDownloadModel.period_id == period
                    )
                    .group_by(TaxDownloadModel.package_id)
                )
            }
            return tuple(
                PreparationEvent.model_validate(row).model_copy(
                    update={
                        "download_count": downloads[row.id][0],
                        "last_download_at": downloads[row.id][1],
                    }
                    if row.id in downloads
                    else {}
                )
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
                access = require_company(uow, actor, company, "tax.read")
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
                # 검토·생성 이력이 저장될 때까지 같은 회사의 대사 확정·해제를 막는다.
                uow.banking.lock(company)
                uow.dimensions.lock_scope(company)
                source = self.tax.preparation_in(uow, company, period)
                # 검토 후 원천이 바뀌면 같은 기간이라도 이전 검토를 새 자료에 적용할 수 없다.
                if source.source_digest != payload.expected_digest:
                    raise StateConflict()
                # 출력 형식이 없으면 독립 검토 요청이다. 원천 작성자의 자기 검토는 차단한다.
                if payload.format is None and actor.user_id in source.source_authors:
                    raise StateConflict()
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
                    # 파일 생성 권한과 조회 권한이 달라져도 과거 파일의 보호 등급은 유지한다.
                    source.payment_details_allowed = DETAIL_PERMISSIONS.issubset(access.permissions)
                    if not source.payment_details_allowed:
                        source.payment_proofs = ()
                    if source.period.tax_type in BOOK_TYPES:
                        for code in sorted(BOOK_READ | {"report.export"}):
                            require_company(uow, actor, company, code)
                    source.details_visible = ASSET_READ.issubset(access.permissions)
                    restrict_reconciliation(source, access.permissions)
                    restrict_inventory(source, access.permissions)
                    event.includes_inventory = any(
                        s.title in INVENTORY_SHEETS for s in source.sheets
                    )
                    event.includes_reconciliation = any(s.title == SOURCE for s in source.sheets)
                    if source.sheets:
                        require_company(uow, actor, company, "report.export")
                    event.includes_assets = any(
                        sheet.title == "자산 취득·상각" for sheet in source.sheets
                    )
                    event.includes_settlements = bool(source.payment_proofs)
                    content, mime, extension = render(
                        document(
                            source, company, now, review, payload.format, creator=actor.user_id
                        ),
                        payload.format,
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
            period = uow.tax.get(TaxPeriodModel, company, event.period_id)
            if not period:
                raise ResourceNotFound()
            if period.tax_type in BOOK_TYPES:
                for code in sorted(BOOK_READ | {"report.download_history"}):
                    require_company(uow, actor, company, code)
            if event.includes_inventory:
                for code in sorted(INVENTORY_READ | {"report.download_history"}):
                    require_company(uow, actor, company, code)
            if event.includes_reconciliation:
                for code in sorted(READ_SCOPE | {"report.download_history"}):
                    require_company(uow, actor, company, code)
            if event.includes_assets:
                for code in sorted(ASSET_READ | {"report.download_history"}):
                    require_company(uow, actor, company, code)
            if event.includes_settlements:
                for permission in sorted(DETAIL_PERMISSIONS):
                    require_company(uow, actor, company, permission)
            stored = uow.tax.get(StorageObjectModel, company, event.storage_object_id)
            if stored is None or stored.status != "AVAILABLE":
                raise ResourceNotFound()
            data = self.storage.read(company, stored.storage_key)
            # 현재 원천으로 다시 만들지 않고 생성 당시 파일의 길이와 해시를 대조한다.
            if len(data) != stored.size_bytes or sha256(data).hexdigest() != event.file_sha256:
                raise StorageUnavailable()
            uow.tax.add(
                TaxDownloadModel(
                    id=uuid4(),
                    company_id=company,
                    actor_id=actor.user_id,
                    period_id=event.period_id,
                    package_id=event.id,
                    source_digest=event.source_digest,
                    created_at=uow.now(),
                )
            )
            return data, stored.content_type, stored.original_filename
