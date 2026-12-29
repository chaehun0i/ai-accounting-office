from collections.abc import Callable
from datetime import date
from typing import TypeVar
from uuid import UUID, uuid4

from pydantic import BaseModel

from app.companies.application.service import require_company
from app.contracts.access_errors import (
    InvalidInput,
    ResourceNotFound,
    StateConflict,
    VersionConflict,
)
from app.core.digests import digest
from app.identity.users.domain.entities import Principal
from app.tax.asset_source import ASSET_READ, attach_assets
from app.tax.book_source import BOOK_READ, BOOK_TYPES, prepare_book
from app.tax.contracts import (
    Period,
    PeriodCreate,
    Preparation,
    Profile,
    ProfileCreate,
    TransactionSource,
    Vat,
    VatCreate,
    VatRequest,
    Withholding,
    WithholdingCreate,
    WithholdingRequest,
)
from app.tax.inventory_source import attach_inventory, restrict_inventory
from app.tax.models import (
    TaxCommandModel,
    TaxPeriodModel,
    TaxProfileModel,
    TaxToolTraceModel,
    VatModel,
    WithholdingModel,
)
from app.tax.payment_evidence import DETAIL_PERMISSIONS, connect_payments
from app.tax.reconciliation_source import attach_reconciliation, restrict_reconciliation
from app.tax.rules import prepare, source_digest
from app.tax.unit_of_work import TaxUnitOfWork

R = TypeVar("R", bound=BaseModel)


class TaxService:
    """회사별 세무 원천을 등록하고 검토자료를 구성한다. 신고나 납부는 수행하지 않는다."""

    def __init__(self, factory: Callable[[], TaxUnitOfWork]) -> None:
        self.factory = factory

    def profiles(self, actor: Principal, company: UUID) -> tuple[Profile, ...]:
        with self.factory() as uow:
            require_company(uow, actor, company, "tax.read")
            return uow.tax.profiles(company)

    def periods(self, actor: Principal, company: UUID) -> tuple[Period, ...]:
        with self.factory() as uow:
            require_company(uow, actor, company, "tax.read")
            return uow.tax.periods(company)

    def _command(
        self,
        actor: Principal,
        company: UUID,
        key: str,
        code: str,
        permission: str,
        payload: BaseModel,
        result_type: type[R],
        create: Callable[[TaxUnitOfWork], R],
    ) -> R:
        if not key.strip() or len(key) > 100:
            raise InvalidInput()
        values = payload.model_dump(mode="json")
        # 버전 검증 도입 전에 저장된 요청도 재시도할 수 있도록 빈 버전 필드는
        # 요청 지문에서 뺀다. 신규 등록을 명시한 0은 지문에 남긴다.
        for field in ("expected_transaction_version", "expected_fact_revision"):
            if values.get(field) is None:
                values.pop(field, None)
        fingerprint = digest(values)
        with self.factory() as uow:
            require_company(uow, actor, company, permission)
            # 재시도에도 현재 권한을 적용한다. 같은 회사의 중복 요청이 동시에
            # 새 차수를 만들지 않도록 잠금 안에서 이전 실행 결과부터 확인한다.
            uow.tax.lock(company)
            old = uow.tax.command(company, actor.user_id, code, key)
            models = {
                "profile": TaxProfileModel,
                "period": TaxPeriodModel,
                "vat": VatModel,
                "withholding": WithholdingModel,
            }
            if old:
                # 같은 키와 내용이면 정정 차수가 이미 바뀌었어도 최초 결과를 반환한다.
                if old.fingerprint != fingerprint:
                    raise StateConflict()
                identifier = getattr(old, f"{code}_id")
                return result_type.model_validate(uow.tax.get(models[code], company, identifier))
            result = create(uow)
            uow.tax.add(
                TaxCommandModel(
                    id=uuid4(),
                    company_id=company,
                    actor_id=actor.user_id,
                    command_code=code,
                    idempotency_key=key,
                    fingerprint=fingerprint,
                    occurred_at=uow.now(),
                    **{f"{code}_id": result.id},  # type: ignore[attr-defined]
                )
            )
            return result

    def create_profile(
        self,
        actor: Principal,
        company: UUID,
        payload: ProfileCreate,
        key: str,
    ) -> Profile:
        def create(uow: TaxUnitOfWork) -> Profile:
            profiles = uow.tax.profiles(company)
            if any(
                p.effective_from <= (payload.effective_to or date.max)
                and payload.effective_from <= (p.effective_to or date.max)
                for p in profiles
            ):
                raise StateConflict()
            return Profile.model_validate(
                uow.tax.add(
                    TaxProfileModel(
                        id=uuid4(),
                        company_id=company,
                        version=len(profiles) + 1,
                        created_by=actor.user_id,
                        created_at=uow.now(),
                        **payload.model_dump(),
                    )
                )
            )

        return self._command(
            actor, company, key, "profile", "company.tax_profile.update", payload, Profile, create
        )

    def create_period(
        self,
        actor: Principal,
        company: UUID,
        payload: PeriodCreate,
        key: str,
    ) -> Period:
        def create(uow: TaxUnitOfWork) -> Period:
            if any(
                p.tax_type == payload.tax_type
                and p.period_start <= payload.period_end
                and payload.period_start <= p.period_end
                for p in uow.tax.periods(company)
            ):
                raise StateConflict()
            return Period.model_validate(
                uow.tax.add(
                    TaxPeriodModel(
                        id=uuid4(),
                        company_id=company,
                        created_by=actor.user_id,
                        created_at=uow.now(),
                        **payload.model_dump(),
                    )
                )
            )

        return self._command(
            actor, company, key, "period", "tax.filing.calculate", payload, Period, create
        )

    def record_vat(
        self,
        actor: Principal,
        company: UUID,
        period_id: UUID,
        payload: VatCreate,
        key: str,
    ) -> Vat:
        def create(uow: TaxUnitOfWork) -> Vat:
            transaction, revision = self._source(uow, company, period_id, payload, "VAT")
            if payload.supply_amount + payload.tax_amount != transaction.amount:
                raise InvalidInput()
            if transaction.direction == "INFLOW" and payload.deductible_status != "NOT_APPLICABLE":
                raise InvalidInput()
            return Vat.model_validate(
                uow.tax.add(
                    VatModel(
                        id=uuid4(),
                        company_id=company,
                        period_id=period_id,
                        revision=revision,
                        transaction_version=transaction.version,
                        source_digest=source_digest(transaction),
                        direction=transaction.direction,
                        created_by=actor.user_id,
                        created_at=uow.now(),
                        **payload.model_dump(include=set(VatCreate.model_fields)),
                    )
                )
            )

        return self._command(
            actor,
            company,
            key,
            "vat",
            "tax.treatment.propose",
            _VatCommand(period_id=period_id, **payload.model_dump()),
            Vat,
            create,
        )

    def record_withholding(
        self,
        actor: Principal,
        company: UUID,
        period_id: UUID,
        payload: WithholdingCreate,
        key: str,
    ) -> Withholding:
        def create(uow: TaxUnitOfWork) -> Withholding:
            transaction, revision = self._source(uow, company, period_id, payload, "WITHHOLDING")
            net = payload.gross_amount - payload.withholding_tax - payload.local_tax
            if transaction.direction != "OUTFLOW" or net != transaction.amount:
                raise InvalidInput()
            if transaction.counterparty_id != payload.payee_id:
                raise InvalidInput()
            return Withholding.model_validate(
                uow.tax.add(
                    WithholdingModel(
                        id=uuid4(),
                        company_id=company,
                        period_id=period_id,
                        revision=revision,
                        transaction_version=transaction.version,
                        source_digest=source_digest(transaction),
                        payment_date=transaction.transaction_date,
                        net_amount=net,
                        created_by=actor.user_id,
                        created_at=uow.now(),
                        **payload.model_dump(include=set(WithholdingCreate.model_fields)),
                    )
                )
            )

        return self._command(
            actor,
            company,
            key,
            "withholding",
            "tax.treatment.propose",
            _WithholdingCommand(period_id=period_id, **payload.model_dump()),
            Withholding,
            create,
        )

    def validate_for_agent(self, actor: Principal, company: UUID, period_id: UUID) -> Preparation:
        """검증한 원천의 해시와 요청자를 도구 실행 이력에 남긴다. 사람의 승인을 대신하지 않는다."""
        with self.factory() as uow:
            access = require_company(uow, actor, company, "tax.read")
            uow.tax.lock(company)
            source = self.preparation_in(uow, company, period_id)
            required = BOOK_READ if source.period.tax_type in BOOK_TYPES else ASSET_READ
            source.details_visible = required.issubset(access.permissions)
            restrict_reconciliation(source, access.permissions)
            restrict_inventory(source, access.permissions)
            if not DETAIL_PERMISSIONS.issubset(access.permissions):
                source.payment_proofs = ()
            uow.tax.add(
                TaxToolTraceModel(
                    id=uuid4(),
                    company_id=company,
                    period_id=period_id,
                    actor_id=actor.user_id,
                    source_digest=source.source_digest,
                    created_at=uow.now(),
                    tool_code="tax.preparation.validate",
                )
            )
            return source

    @staticmethod
    def _source(
        uow: TaxUnitOfWork,
        company: UUID,
        period_id: UUID,
        payload: VatCreate | WithholdingCreate,
        tax_type: str,
    ) -> tuple["Transaction", int]:
        """회사와 기간에 속한 원거래를 검증하고 다음 세무 사실 차수를 반환한다."""
        period = uow.tax.get(TaxPeriodModel, company, period_id)
        transaction = uow.transactions.get(company, payload.transaction_id, lock=True)
        if period is None or transaction is None:
            raise ResourceNotFound()
        if isinstance(payload, (VatRequest, WithholdingRequest)) and (
            payload.expected_transaction_version is not None
            and payload.expected_transaction_version != transaction.version
        ):
            raise StateConflict()
        if (
            period.tax_type != tax_type
            or not period.period_start <= transaction.transaction_date <= period.period_end
            or transaction.status in ("EXCLUDED", "DUPLICATE_REVIEW")
        ):
            raise InvalidInput()
        if payload.evidence_id and not uow.reference_exists(
            company, "evidence", payload.evidence_id
        ):
            raise ResourceNotFound()
        # 같은 거래라도 부가세 분류와 원천세 지급자료는 각자 정정 이력을 관리한다.
        vat, withholding = uow.tax.facts(company)
        old = next(
            (
                r
                for r in (vat if tax_type == "VAT" else withholding)
                if r.transaction_id == transaction.id
            ),
            None,
        )
        expected = (
            payload.expected_fact_revision
            if isinstance(payload, (VatRequest, WithholdingRequest))
            else None
        )
        current = old.revision if old else 0
        # 원거래가 그대로여도 다른 담당자가 세무 자료만 먼저 정정할 수 있다.
        # 차수 생략은 최초 등록에만 허용하며, 정정으로 귀속 기간을 옮길 수 없다.
        if (expected or 0) != current or (old and old.period_id != period_id):
            raise VersionConflict()
        return transaction, current + 1

    def asset_periods(
        self, actor: Principal, company: UUID, period_id: UUID
    ) -> list[dict[str, object]]:
        """세무기간에 온전히 포함된 월별 대사 화면만 연결한다. 세액 계산에는 쓰지 않는다."""
        with self.factory() as uow:
            for code in ("tax.read", "asset.read", "ledger.read", "period.read"):
                require_company(uow, actor, company, code)
            period = uow.tax.get(TaxPeriodModel, company, period_id)
            if period is None:
                raise ResourceNotFound()
            return [
                {"id": p.id, "end_date": p.end_date, "status": p.status}
                for p in uow.periods.list(company)
                if period.period_start <= p.start_date and p.end_date <= period.period_end
            ]

    def preparation(self, actor: Principal, company: UUID, period_id: UUID) -> Preparation:
        with self.factory() as uow:
            access = require_company(uow, actor, company, "tax.read")
            uow.tax.lock(company)
            prepared = self.preparation_in(
                uow,
                company,
                period_id,
                include_transactions="transaction.read" in access.permissions,
            )

            required = BOOK_READ if prepared.period.tax_type in BOOK_TYPES else ASSET_READ
            prepared.details_visible = required.issubset(access.permissions)
            restrict_reconciliation(prepared, access.permissions)
            restrict_inventory(prepared, access.permissions)
            prepared.payment_details_allowed = DETAIL_PERMISSIONS.issubset(access.permissions)
            if not prepared.payment_details_allowed:
                prepared.payment_proofs = ()
            return prepared

    @staticmethod
    def preparation_in(
        uow: TaxUnitOfWork, company: UUID, period_id: UUID, *, include_transactions: bool = False
    ) -> Preparation:
        period = uow.tax.get(TaxPeriodModel, company, period_id)
        if period is None:
            raise ResourceNotFound()
        if period.tax_type in BOOK_TYPES:
            book = prepare_book(
                uow.session, company, Period.model_validate(period), uow.tax.profiles(company)
            )
            attach_reconciliation(uow.session, company, book)
            attach_inventory(uow.session, company, book)
            return book
        vat, withholding = uow.tax.facts(company)
        transactions = uow.tax.transactions(company, period.period_start, period.period_end)
        result = prepare(
            Period.model_validate(period),
            uow.tax.profiles(company),
            vat,
            withholding,
            transactions,
        )
        attach_assets(uow.session, company, result)
        connect_payments(uow.session, company, result, transactions)
        attach_reconciliation(uow.session, company, result)
        if include_transactions:
            result.candidates = tuple(
                TransactionSource.model_validate(row)
                for row in transactions
                if row.status == "READY_FOR_ACCOUNTING"
                and (
                    period.tax_type == "VAT" or (row.direction == "OUTFLOW" and row.counterparty_id)
                )
            )
        return result


from app.accounting.transactions.domain.entities import Transaction  # noqa: E402


class _VatCommand(VatRequest):
    period_id: UUID


class _WithholdingCommand(WithholdingRequest):
    period_id: UUID
