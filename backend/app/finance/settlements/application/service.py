"""확정 전표를 근거로 채권채무와 배분 사실을 관리합니다."""

import builtins
from collections.abc import Callable
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from app.accounting.journals.application.posted_facts import posted_journal
from app.accounting.journals.domain.entities import Journal
from app.accounting.journals.domain.errors import AccountingError
from app.companies.application.service import require_company
from app.contracts.access_errors import ResourceNotFound
from app.finance.receivables.application.service import ObligationService
from app.finance.settlements.application.contracts import FinanceUnitOfWork
from app.finance.settlements.application.policy import (
    advance_account_ids,
    cash_account_ids,
    control_account_ids,
    fingerprint,
    permission,
    require_currency,
)
from app.finance.settlements.domain.entities import Allocation, Settlement, SettlementPosition
from app.finance.settlements.domain.rules import check_version, positive
from app.identity.users.domain.entities import Principal


def check_settlement_source(uow: FinanceUnitOfWork, company: UUID, journal_id: UUID) -> Journal:
    # 같은 요청 재시도는 기존 영수증으로 돌려주되, 새 배분은 마감과 경합하지 않게 한다.
    journal = posted_journal(uow, company, journal_id)
    uow.lock_period(company, journal.accounting_period_id)
    period = uow.periods.get(company_id=company, resource_id=journal.accounting_period_id)
    if period is None or period.status != "OPEN":
        raise AccountingError("PERIOD_NOT_OPEN", "열린 정산 기간에서만 변경할 수 있습니다.", 409)
    if uow.journals.reversal(company, journal_id):
        raise AccountingError(
            "SETTLEMENT_REVERSAL_REVIEW", "역분개 전표의 처리 상태를 확인하세요.", 409
        )

    return journal


class FinanceService(ObligationService):
    def __init__(self, factory: Callable[[], FinanceUnitOfWork]) -> None:
        self.factory = factory

    def settlements(
        self, actor: Principal, company: UUID, kind: str, target: UUID | None = None
    ) -> builtins.list[Settlement]:
        with self.factory() as uow:
            require_company(uow, actor, company, permission(kind))
            if target and uow.obligations(kind).get(company, target, date.max) is None:
                raise ResourceNotFound()
            return uow.settlements(kind).list(company, target)

    def confirmed_journal_for_reversal(
        self, actor: Principal, company: UUID, kind: str, resource: UUID, version: int
    ) -> Journal:
        with self.factory() as uow:
            require_company(uow, actor, company, permission(kind))
            require_company(uow, actor, company, "settlement.reverse")
            value = uow.settlements(kind).get(company, resource)
            if value is None:
                raise ResourceNotFound()
            check_version(value.version, version)
            if value.status == "DRAFT":
                raise AccountingError(
                    "SETTLEMENT_NOT_CONFIRMED", "확정 정산만 취소할 수 있습니다.", 409
                )
            return posted_journal(uow, company, value.journal_entry_id)

    def positions(
        self, actor: Principal, company: UUID, kind: str, as_of: date
    ) -> builtins.list[SettlementPosition]:
        result = []
        for row in self.settlements(actor, company, kind):
            if row.settlement_date > as_of:
                continue
            applications = tuple(
                event for event in row.applications if event.effective_date <= as_of
            )
            visible = bool(row.reversal_date and row.reversal_date <= as_of)
            reversed_now = (
                visible
                and row.reversal_date is not None
                and row.reversal_date >= row.settlement_date
                and row.reversal_status == "POSTED"
                and row.status != "DRAFT"
            )
            spent = sum(
                (line.allocated_amount for event in applications for line in event.lines),
                Decimal(0),
            )
            active = row.status != "DRAFT" and not reversed_now
            result.append(
                SettlementPosition(
                    id=row.id,
                    journal_id=row.journal_entry_id,
                    settlement_date=row.settlement_date,
                    status="REVERSED" if reversed_now else row.status,
                    net_allocated=row.total_amount - row.unapplied_amount + spent
                    if active
                    else Decimal(0),
                    available_to_apply=row.unapplied_amount - spent if active else Decimal(0),
                    reversal_id=row.reversal_id if visible else None,
                    reversal_status=row.reversal_status if visible else None,
                    reversal_date=row.reversal_date if visible else None,
                    applications=applications,
                )
            )
        return result

    def create(
        self,
        actor: Principal,
        company: UUID,
        kind: str,
        journal_id: UUID,
        settlement_date: date,
        total_amount: Decimal,
        method: str,
        reference_no: str,
        key: str,
    ) -> Settlement:
        positive(total_amount)
        if method not in {"BANK_TRANSFER", "CASH", "OTHER"}:
            raise AccountingError("BUSINESS_RULE_VIOLATION", "수금·지급 방법을 확인해 주세요.")
        command = f"{kind}_CREATE"
        digest = fingerprint(journal_id, settlement_date, total_amount, method, reference_no)
        with self.factory() as uow:
            require_company(uow, actor, company, permission(kind, command=True))
            require_currency(uow, company)
            uow.lock_command(company, actor.user_id, command, key)
            repo = uow.settlements(kind)
            replay = repo.replay(company, actor.user_id, command, key, digest)
            if replay:
                value = repo.get(company, replay)
                assert value is not None
                return value
            journal = check_settlement_source(uow, company, journal_id)
            if journal.entry_date != settlement_date or journal.reversal_of_id:
                raise AccountingError(
                    "BUSINESS_RULE_VIOLATION", "수금·지급 전표와 일자를 확인해 주세요."
                )
            if repo.origin(company, journal_id) or uow.settlements(
                "AP" if kind == "AR" else "AR"
            ).origin(company, journal_id):
                raise AccountingError(
                    "IDEMPOTENCY_CONFLICT", "이미 등록한 수금·지급 전표입니다.", 409
                )
            value = Settlement(
                id=uuid4(),
                company_id=company,
                journal_entry_id=journal_id,
                settlement_date=settlement_date,
                total_amount=total_amount,
                currency_code="KRW",
                method=method,
                reference_no=reference_no,
                status="DRAFT",
                version=1,
                unapplied_amount=total_amount,
                allocations=(),
            )
            repo.add(value, actor.user_id)
            stored = repo.get(company, value.id)
            assert stored is not None
            repo.receipt(company, actor.user_id, command, key, digest, stored)
            return stored

    def change(
        self,
        actor: Principal,
        company: UUID,
        kind: str,
        resource: UUID,
        expected_version: int,
        key: str,
        allocations: tuple[Allocation, ...] | None = None,
    ) -> Settlement:
        command = f"{kind}_{'CONFIRM' if allocations is None else 'ALLOCATE'}"
        parts = tuple(
            (str(line.target_id), format(line.allocated_amount, ".4f"), line.expected_version)
            for line in sorted(allocations or (), key=lambda line: line.target_id)
        )
        digest = fingerprint(resource, expected_version, parts)
        with self.factory() as uow:
            require_company(uow, actor, company, permission(kind, command=True))
            uow.lock_command(company, actor.user_id, command, key)
            repo = uow.settlements(kind)
            replay = repo.replay(company, actor.user_id, command, key, digest)
            if replay:
                value = repo.get(company, replay)
                assert value is not None
                return value
            value = repo.get(company, resource, lock=True)
            if value is None:
                raise ResourceNotFound()
            require_currency(uow, company)
            check_version(value.version, expected_version)
            if value.status != "DRAFT":
                raise AccountingError(
                    "STATE_TRANSITION_NOT_ALLOWED", "이미 확정한 배분은 변경할 수 없습니다.", 409
                )
            check_settlement_source(uow, company, value.journal_entry_id)
            lines = value.allocations if allocations is None else allocations
            if len({line.target_id for line in lines}) != len(lines):
                raise AccountingError("BUSINESS_RULE_VIOLATION", "배분 대상이 중복되었습니다.")
            if sum((line.allocated_amount for line in lines), Decimal(0)) > value.total_amount:
                raise AccountingError(
                    "SETTLEMENT_ALLOCATION_EXCEEDED", "배분 합계가 수금·지급액을 초과합니다."
                )
            groups: dict[tuple[UUID, UUID], Decimal] = {}
            for line in sorted(lines, key=lambda line: line.target_id):
                positive(line.allocated_amount)
                target = uow.obligations(kind).get(company, line.target_id, date.max, lock=True)
                if target is None:
                    raise ResourceNotFound()
                if target.origin_journal_id and uow.journals.reversal(
                    company, target.origin_journal_id
                ):
                    raise AccountingError(
                        "SETTLEMENT_REVERSAL_REVIEW", "발생 전표의 역분개를 확인하세요.", 409
                    )
                check_version(target.version, line.expected_version)
                if target.origin_date > value.settlement_date:
                    raise AccountingError(
                        "BUSINESS_RULE_VIOLATION", "발생일 이전에는 배분할 수 없습니다."
                    )
                if uow.obligations(kind).has_later_correction(
                    company, target.id, value.settlement_date
                ):
                    raise AccountingError(
                        "SETTLEMENT_TARGET_STALE",
                        "후속 정정이 있는 채권·채무는 소급 배분할 수 없습니다.",
                        409,
                    )
                if line.allocated_amount > target.outstanding_amount:
                    raise AccountingError(
                        "SETTLEMENT_ALLOCATION_EXCEEDED", "배분액이 남은 잔액을 초과합니다."
                    )
                group = (target.account_id, target.counterparty_id)
                groups[group] = groups.get(group, Decimal(0)) + line.allocated_amount
            if allocations is not None:
                repo.replace_allocations(value, lines)
            else:
                self._validate_accounting(uow, company, kind, value, groups)
                repo.confirm(value)
                for line in lines:
                    uow.obligations(kind).refresh(company, line.target_id)
            result = repo.get(company, resource)
            assert result is not None
            repo.receipt(company, actor.user_id, command, key, digest, result)
            uow.governance.audit(
                company,
                actor.user_id,
                command,
                value.journal_entry_id,
                key,
                value.status,
                result.status,
                datetime.now(UTC),
            )
            return result

    def apply(
        self,
        actor: Principal,
        company: UUID,
        kind: str,
        resource: UUID,
        version: int,
        journal_id: UUID,
        journal_version: int,
        reason: str,
        lines: tuple[Allocation, ...],
        key: str,
    ) -> Settlement:
        if not lines or len({line.target_id for line in lines}) != len(lines):
            raise AccountingError(
                "SETTLEMENT_TARGET_DUPLICATE", "서로 다른 배분 대상을 선택하세요."
            )
        lines = tuple(sorted(lines, key=lambda line: line.target_id))
        command = f"{kind}_APPLY"
        digest = fingerprint(resource, version, journal_id, journal_version, reason, lines)
        with self.factory() as uow:
            # 기존 확정·기표와 같은 회사 행 잠금을 먼저 얻는다.
            require_company(uow, actor, company, permission(kind, command=True))
            require_company(uow, actor, company, "settlement.allocate")
            require_company(uow, actor, company, "journal.read")
            uow.lock_command(company, actor.user_id, command, key)
            repo = uow.settlements(kind)
            replay = repo.replay(company, actor.user_id, command, key, digest)
            if replay:
                saved = repo.get(company, replay)
                assert saved is not None
                return saved
            value = repo.get(company, resource, lock=True)
            if value is None:
                raise ResourceNotFound()
            check_version(value.version, version)
            if value.status != "UNAPPLIED" or value.reversal_id or not reason.strip():
                raise AccountingError(
                    "SETTLEMENT_NOT_APPLICABLE", "유효한 미배분 수금·지급을 선택하세요.", 409
                )
            if repo.application_exists(company, journal_id):
                raise AccountingError(
                    "SETTLEMENT_APPLICATION_EXISTS", "이미 연결된 대체 전표입니다.", 409
                )
            source = posted_journal(uow, company, value.journal_entry_id)
            journal = check_settlement_source(uow, company, journal_id)
            check_version(journal.version, journal_version)
            if (
                journal.source_type != "MANUAL"
                or journal.reversal_of_id
                or journal.entry_date < value.settlement_date
                or not journal.approval_id
                or journal.approved_by is None
                or journal.approved_by == journal.created_by
                or any(item.effective_date > journal.entry_date for item in value.applications)
            ):
                raise AccountingError(
                    "SETTLEMENT_APPLICATION_SOURCE",
                    "승인·기표된 대체 전표의 일자와 출처를 확인하세요.",
                    409,
                )

            # 원전표가 하나의 거래처 선수금·선급금을 명확히 보유한 경우만 적용한다.
            advances = advance_account_ids(uow, company, kind)
            source_lines = [line for line in source.lines if line.account_id in advances]
            if len(source_lines) != 1:
                raise AccountingError(
                    "SETTLEMENT_ADVANCE_UNVERIFIED",
                    "원전표의 선수금·선급금 계정을 확인하세요.",
                    409,
                )
            advance = source_lines[0]
            original_amount = (
                advance.credit_amount - advance.debit_amount
                if kind == "AR"
                else advance.debit_amount - advance.credit_amount
            )
            if advance.counterparty_id is None or original_amount != value.unapplied_amount:
                raise AccountingError(
                    "SETTLEMENT_ADVANCE_UNVERIFIED",
                    "원전표의 거래처와 미배분 금액을 확인하세요.",
                    409,
                )
            total = sum((positive(line.allocated_amount) for line in lines), Decimal(0))
            spent = sum(
                (line.allocated_amount for app in value.applications for line in app.lines),
                Decimal(0),
            )
            if spent + total > value.unapplied_amount:
                raise AccountingError(
                    "SETTLEMENT_ALLOCATION_EXCEEDED", "가용 미배분액을 초과했습니다.", 409
                )

            targets = uow.obligations(kind)
            control = control_account_ids(uow, company, kind)
            direction = Decimal(1) if kind == "AR" else Decimal(-1)
            party = advance.counterparty_id
            expected = {(advance.account_id, party): total * direction}
            for line in lines:
                target = targets.get(company, line.target_id, journal.entry_date, lock=True)
                if target is None:
                    raise ResourceNotFound()
                latest = targets.get(company, line.target_id, date.max)
                assert latest is not None
                check_version(target.version, line.expected_version)
                if (
                    target.origin_date > journal.entry_date
                    or not target.origin_journal_id
                    or uow.journals.reversal(company, target.origin_journal_id)
                    or target.counterparty_id != party
                    or target.account_id not in control
                    or targets.has_later_correction(company, target.id, journal.entry_date)
                    or latest.outstanding_amount != target.outstanding_amount
                    or line.allocated_amount > target.outstanding_amount
                ):
                    raise AccountingError(
                        "SETTLEMENT_TARGET_STALE",
                        "대상의 발생일·거래처·최신 잔액을 확인하세요.",
                        409,
                    )
                group = (target.account_id, party)
                expected[group] = (
                    expected.get(group, Decimal(0)) - line.allocated_amount * direction
                )
            actual: dict[tuple[UUID, UUID], Decimal] = {}
            for entry in journal.lines:
                if entry.counterparty_id != party or (entry.account_id, party) not in expected:
                    raise AccountingError(
                        "SETTLEMENT_JOURNAL_MISMATCH",
                        "대체 전표에 다른 계정이나 거래처가 있습니다.",
                        409,
                    )
                group = (entry.account_id, party)
                actual[group] = (
                    actual.get(group, Decimal(0)) + entry.debit_amount - entry.credit_amount
                )
            if actual != expected or len(journal.lines) != len(expected):
                raise AccountingError(
                    "SETTLEMENT_JOURNAL_MISMATCH", "대체 전표와 배분 금액이 일치하지 않습니다.", 409
                )
            repo.apply(value, journal_id, journal.entry_date, reason.strip(), actor.user_id, lines)
            for line in lines:
                targets.refresh(company, line.target_id)
            stored = repo.get(company, resource)
            assert stored is not None
            repo.receipt(company, actor.user_id, command, key, digest, stored)
            uow.governance.audit(
                company,
                actor.user_id,
                command,
                journal_id,
                key,
                str(spent),
                str(spent + total),
                datetime.now(UTC),
            )
            return stored

    @staticmethod
    def _validate_accounting(
        uow: FinanceUnitOfWork,
        company: UUID,
        kind: str,
        value: Settlement,
        allocated: dict[tuple[UUID, UUID], Decimal],
    ) -> None:
        journal = posted_journal(uow, company, value.journal_entry_id)
        actual: dict[tuple[UUID, UUID], Decimal] = {}
        cash = Decimal(0)
        control_ids = control_account_ids(uow, company, kind)
        bank_ids = cash_account_ids(uow, company)
        for line in journal.lines:
            account = uow.accounts.get(company_id=company, resource_id=line.account_id)
            assert account is not None
            control = (
                line.credit_amount - line.debit_amount
                if kind == "AR"
                else line.debit_amount - line.credit_amount
            )
            if account.id in control_ids:
                if line.counterparty_id is None or control <= 0:
                    raise AccountingError(
                        "BUSINESS_RULE_VIOLATION", "배분 대상 전표의 거래처와 방향을 확인해 주세요."
                    )
                group = (line.account_id, line.counterparty_id)
                actual[group] = actual.get(group, Decimal(0)) + control
            if account.id in bank_ids:
                cash += (
                    line.debit_amount - line.credit_amount
                    if kind == "AR"
                    else line.credit_amount - line.debit_amount
                )
        if actual != allocated or cash != value.total_amount:
            raise AccountingError(
                "SETTLEMENT_JOURNAL_MISMATCH",
                "배분 내역과 확정 전표의 거래처·계정·금액이 일치하지 않습니다.",
                409,
            )
