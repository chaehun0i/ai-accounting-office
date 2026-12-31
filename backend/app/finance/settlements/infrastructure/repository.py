"""수금·지급 헤더, 배분 행과 typed 멱등 영수증을 관리합니다."""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import cast
from uuid import UUID, uuid4

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from app.accounting.journals.infrastructure.models import JournalModel
from app.finance.settlements.domain.entities import (
    Allocation,
    Application,
    AppliedAllocation,
    Settlement,
)
from app.finance.settlements.infrastructure.models import (
    CollectionAllocationModel,
    CollectionModel,
    FinanceReceiptModel,
    PaymentAllocationModel,
    PaymentModel,
    SettlementApplicationLineModel,
    SettlementApplicationModel,
)
from app.intake.domain.errors import IdempotencyConflict


class SettlementRepository:
    def __init__(self, session: Session, kind: str) -> None:
        self.session = session
        self.kind = kind
        self.model = CollectionModel if kind == "AR" else PaymentModel
        self.line = CollectionAllocationModel if kind == "AR" else PaymentAllocationModel
        self.header_column = "collection_id" if kind == "AR" else "payment_id"
        self.target_column = "receivable_id" if kind == "AR" else "payable_id"
        self.date_column = "received_date" if kind == "AR" else "payment_date"

    def origin(self, company: UUID, journal: UUID) -> UUID | None:
        return self.session.scalar(
            select(self.model.id).where(
                self.model.company_id == company,
                self.model.journal_entry_id == journal,
            )
        )

    def get(self, company_id: UUID, resource_id: UUID, *, lock: bool = False) -> Settlement | None:
        query = select(self.model).where(
            self.model.company_id == company_id, self.model.id == resource_id
        )
        if lock:
            query = query.with_for_update()
        row = cast(CollectionModel | PaymentModel | None, self.session.scalar(query))
        if row is None:
            return None
        lines = tuple(
            Allocation(
                target_id=getattr(line, self.target_column),
                allocated_amount=cast(
                    CollectionAllocationModel | PaymentAllocationModel, line
                ).allocated_amount,
                expected_version=cast(
                    CollectionAllocationModel | PaymentAllocationModel, line
                ).expected_version,
            )
            for line in self.session.scalars(
                select(self.line)
                .where(
                    self.line.company_id == company_id,
                    getattr(self.line, self.header_column) == resource_id,
                )
                .order_by(getattr(self.line, self.target_column))
            )
        )
        reversal = self.session.execute(
            select(JournalModel.id, JournalModel.status, JournalModel.entry_date).where(
                JournalModel.company_id == company_id,
                JournalModel.reversal_of_id == row.journal_entry_id,
            )
        ).one_or_none()
        applications = self.applications(company_id, resource_id)
        return Settlement(
            applications=applications,
            reversal_id=reversal.id if reversal else None,
            reversal_status=reversal.status if reversal else None,
            reversal_date=reversal.entry_date if reversal else None,
            id=row.id,
            company_id=company_id,
            journal_entry_id=row.journal_entry_id,
            settlement_date=getattr(row, self.date_column),
            total_amount=row.total_amount,
            currency_code=row.currency_code,
            method=row.method,
            reference_no=row.reference_no,
            status=row.status,
            version=row.version,
            unapplied_amount=row.total_amount
            - sum(
                (line.allocated_amount for line in lines),
                Decimal("0"),
            ),
            allocations=lines,
        )

    def applications(self, company: UUID, resource: UUID) -> tuple[Application, ...]:
        app = SettlementApplicationModel
        line = SettlementApplicationLineModel
        is_ar = self.model is CollectionModel
        source = app.collection_id if is_ar else app.payment_id
        target = line.receivable_id if is_ar else line.payable_id
        grouped: dict[UUID, tuple[SettlementApplicationModel, list[AppliedAllocation]]] = {}
        for header, target_id, amount in self.session.execute(
            select(app, target, line.amount)
            .join(line, (line.company_id == app.company_id) & (line.application_id == app.id))
            .where(app.company_id == company, source == resource, target.is_not(None))
            .order_by(app.effective_date, app.id, target)
        ):
            assert target_id is not None
            grouped.setdefault(header.id, (header, []))[1].append(
                AppliedAllocation(target_id=target_id, allocated_amount=amount)
            )
        return tuple(
            Application(
                id=row.id,
                journal_id=row.journal_id,
                effective_date=row.effective_date,
                reason=row.reason,
                lines=tuple(lines),
            )
            for row, lines in grouped.values()
        )

    def list(self, company: UUID, target: UUID | None = None) -> list[Settlement]:
        query = select(self.model.id).where(self.model.company_id == company)
        if target:
            line = SettlementApplicationLineModel
            app = SettlementApplicationModel
            is_ar = self.model is CollectionModel
            direct = select(getattr(self.line, self.header_column)).where(
                self.line.company_id == company, getattr(self.line, self.target_column) == target
            )
            applied = (
                select(app.collection_id if is_ar else app.payment_id)
                .join(line, line.application_id == app.id)
                .where(
                    app.company_id == company,
                    line.company_id == company,
                    (line.receivable_id if is_ar else line.payable_id) == target,
                )
            )
            query = query.where(or_(self.model.id.in_(direct), self.model.id.in_(applied)))
        ids = self.session.scalars(query.order_by(self.model.created_at, self.model.id))
        return [value for resource in ids if (value := self.get(company, resource)) is not None]

    def add(self, value: Settlement, actor: UUID) -> None:
        self.session.add(
            self.model(
                id=value.id,
                company_id=value.company_id,
                journal_entry_id=value.journal_entry_id,
                **{self.date_column: value.settlement_date},
                total_amount=value.total_amount,
                currency_code=value.currency_code,
                method=value.method,
                reference_no=value.reference_no,
                status="DRAFT",
                version=1,
                created_by=actor,
            )
        )
        self.session.flush()

    def replace_allocations(self, value: Settlement, lines: tuple[Allocation, ...]) -> None:
        self.session.execute(
            delete(self.line).where(
                self.line.company_id == value.company_id,
                getattr(self.line, self.header_column) == value.id,
            )
        )
        now = datetime.now(UTC)
        for line in lines:
            self.session.add(
                self.line(
                    id=uuid4(),
                    company_id=value.company_id,
                    **{self.header_column: value.id, self.target_column: line.target_id},
                    allocated_amount=line.allocated_amount,
                    expected_version=line.expected_version,
                    created_at=now,
                )
            )
        row = cast(
            CollectionModel | PaymentModel | None,
            self.session.scalar(
                select(self.model).where(
                    self.model.company_id == value.company_id, self.model.id == value.id
                )
            ),
        )
        assert row is not None
        row.version += 1
        row.updated_at = now
        self.session.flush()

    def application_exists(self, company: UUID, journal: UUID) -> bool:
        app = SettlementApplicationModel
        return (
            self.session.scalar(
                select(app.id).where(app.company_id == company, app.journal_id == journal)
            )
            is not None
        )

    def apply(
        self,
        value: Settlement,
        journal: UUID,
        day: date,
        reason: str,
        actor: UUID,
        lines: tuple[Allocation, ...],
    ) -> None:
        is_ar = self.model is CollectionModel
        resource = uuid4()
        self.session.add(
            SettlementApplicationModel(
                id=resource,
                company_id=value.company_id,
                collection_id=value.id if is_ar else None,
                payment_id=value.id if not is_ar else None,
                journal_id=journal,
                effective_date=day,
                reason=reason,
                created_by=actor,
                created_at=datetime.now(UTC),
            )
        )
        self.session.flush()
        self.session.add_all(
            SettlementApplicationLineModel(
                id=uuid4(),
                company_id=value.company_id,
                application_id=resource,
                receivable_id=line.target_id if is_ar else None,
                payable_id=line.target_id if not is_ar else None,
                amount=line.allocated_amount,
            )
            for line in lines
        )
        self.session.flush()

    def confirm(self, value: Settlement) -> None:
        row = cast(
            CollectionModel | PaymentModel | None,
            self.session.scalar(
                select(self.model).where(
                    self.model.company_id == value.company_id, self.model.id == value.id
                )
            ),
        )
        assert row is not None
        row.status = "UNAPPLIED" if value.unapplied_amount > 0 else "CONFIRMED"
        row.confirmed_at = row.updated_at = datetime.now(UTC)
        row.version += 1
        self.session.flush()

    def replay(
        self, company: UUID, actor: UUID, command: str, key: str, fingerprint: str
    ) -> UUID | None:
        row = self.session.scalar(
            select(FinanceReceiptModel).where(
                FinanceReceiptModel.company_id == company,
                FinanceReceiptModel.actor_id == actor,
                FinanceReceiptModel.command_code == command,
                FinanceReceiptModel.idempotency_key == key,
            )
        )
        if row and row.request_fingerprint != fingerprint:
            raise IdempotencyConflict()
        return row.collection_id or row.payment_id if row else None

    def receipt(
        self,
        company: UUID,
        actor: UUID,
        command: str,
        key: str,
        fingerprint: str,
        value: Settlement,
    ) -> None:
        self.session.add(
            FinanceReceiptModel(
                id=uuid4(),
                company_id=company,
                actor_id=actor,
                command_code=command,
                idempotency_key=key,
                request_fingerprint=fingerprint,
                **{self.header_column: value.id},
                result_version=value.version,
                created_at=datetime.now(UTC),
            )
        )
        self.session.flush()
