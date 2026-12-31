"""원천 분개와 확정 배분으로 기준일별 보조부를 조회합니다."""

import builtins
from datetime import date
from decimal import Decimal
from typing import cast
from uuid import UUID, uuid4

from sqlalchemy import Select, case, func, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.selectable import Exists

from app.accounting.journals.infrastructure.models import JournalEvidenceModel, JournalModel
from app.accounting.transactions.infrastructure.models import TransactionModel
from app.finance.invoices.infrastructure.models import ObligationAdjustmentModel
from app.finance.payables.infrastructure.models import PayableModel
from app.finance.receivables.domain.entities import Obligation
from app.finance.receivables.infrastructure.models import ReceivableModel
from app.finance.settlements.domain.rules import target_status
from app.finance.settlements.infrastructure.models import (
    CollectionAllocationModel,
    CollectionModel,
    PaymentAllocationModel,
    PaymentModel,
    SettlementApplicationLineModel,
    SettlementApplicationModel,
)
from app.master_data.counterparties.infrastructure.models import CounterpartyModel


class ObligationRepository:
    def __init__(self, session: Session, kind: str) -> None:
        self.session = session
        self.model = ReceivableModel if kind == "AR" else PayableModel
        self.header = CollectionModel if kind == "AR" else PaymentModel
        self.allocation = CollectionAllocationModel if kind == "AR" else PaymentAllocationModel
        self.target_column = "receivable_id" if kind == "AR" else "payable_id"
        self.header_column = "collection_id" if kind == "AR" else "payment_id"
        self.date_column = "received_date" if kind == "AR" else "payment_date"

    def _posted_reversal(self, as_of: date) -> Exists:
        # 당시 정산을 보존하고 기표된 역분개 유효일 이후에만 배분을 제외한다.
        return (
            select(JournalModel.id)
            .where(
                JournalModel.company_id == self.header.company_id,
                JournalModel.reversal_of_id == self.header.journal_entry_id,
                JournalModel.status == "POSTED",
                JournalModel.entry_date >= getattr(self.header, self.date_column),
                JournalModel.entry_date <= as_of,
            )
            .correlate(self.header)
            .exists()
        )

    def correction_count_after(self, company: UUID, target: UUID, as_of: date) -> int:
        """세무 증거의 시점에는 아직 적용되지 않은 정정 버전을 제외한다."""
        app = SettlementApplicationModel
        line = SettlementApplicationLineModel
        following = (
            self.session.scalar(
                select(func.count(line.id))
                .join(app, (app.id == line.application_id) & (app.company_id == line.company_id))
                .where(
                    line.company_id == company,
                    getattr(line, self.target_column) == target,
                    app.effective_date > as_of,
                )
            )
            or 0
        )
        reversals = (
            self.session.scalar(
                select(func.count(JournalModel.id))
                .join(self.header, self.header.journal_entry_id == JournalModel.reversal_of_id)
                .join(
                    self.allocation, getattr(self.allocation, self.header_column) == self.header.id
                )
                .where(
                    JournalModel.company_id == company,
                    self.header.company_id == company,
                    self.allocation.company_id == company,
                    self.header.status != "DRAFT",
                    getattr(self.allocation, self.target_column) == target,
                    JournalModel.status == "POSTED",
                    JournalModel.entry_date > as_of,
                    JournalModel.entry_date >= getattr(self.header, self.date_column),
                )
            )
            or 0
        )
        return int(following + reversals)

    def has_later_correction(self, company: UUID, target: UUID, day: date) -> bool:
        app = SettlementApplicationModel
        line = SettlementApplicationLineModel
        column = getattr(line, self.target_column)
        later_app = (
            select(line.id)
            .join(app, app.id == line.application_id)
            .where(
                line.company_id == company,
                app.company_id == company,
                column == target,
                app.effective_date > day,
            )
        )
        later_reversal = (
            select(JournalModel.id)
            .join(self.header, self.header.journal_entry_id == JournalModel.reversal_of_id)
            .join(self.allocation, getattr(self.allocation, self.header_column) == self.header.id)
            .where(
                JournalModel.company_id == company,
                self.header.company_id == company,
                self.allocation.company_id == company,
                getattr(self.allocation, self.target_column) == target,
                JournalModel.status == "POSTED",
                JournalModel.entry_date > day,
            )
        )
        return self.session.scalar(select(later_app.exists() | later_reversal.exists())) is True

    def _application_amounts(
        self, company: UUID, as_of: date
    ) -> Select[tuple[UUID | None, Decimal]]:
        header = SettlementApplicationModel
        line = SettlementApplicationLineModel
        target = line.receivable_id if self.target_column == "receivable_id" else line.payable_id
        return (
            select(target, func.sum(line.amount))
            .join(
                header, (header.company_id == line.company_id) & (header.id == line.application_id)
            )
            .where(
                header.company_id == company, header.effective_date <= as_of, target.is_not(None)
            )
            .group_by(target)
        )

    def allocated(self, company: UUID, target: UUID, as_of: date) -> Decimal:
        projected = self._application_amounts(company, as_of).subquery()
        applied = self.session.scalar(
            select(projected.c[1]).where(projected.c[0] == target)
        ) or Decimal(0)
        return applied + (
            self.session.scalar(
                select(func.coalesce(func.sum(self.allocation.allocated_amount), 0))
                .join(self.header, getattr(self.allocation, self.header_column) == self.header.id)
                .where(
                    self.allocation.company_id == company,
                    self.header.company_id == company,
                    getattr(self.allocation, self.target_column) == target,
                    self.header.status != "DRAFT",
                    getattr(self.header, self.date_column) <= as_of,
                    ~self._posted_reversal(as_of),
                )
            )
            or Decimal("0")
        )

    def _read(self, row: ReceivableModel | PayableModel, as_of: date) -> Obligation:
        journal = self.session.scalar(
            select(JournalModel).where(
                JournalModel.company_id == row.company_id, JournalModel.id == row.origin_journal_id
            )
        )
        cp = self.session.scalar(
            select(CounterpartyModel).where(
                CounterpartyModel.company_id == row.company_id,
                CounterpartyModel.id == row.counterparty_id,
            )
        )
        assert cp is not None
        transaction_id = row.source_transaction_id or (
            journal.source_transaction_id if journal else None
        )
        transaction = (
            self.session.scalar(
                select(TransactionModel).where(
                    TransactionModel.company_id == row.company_id,
                    TransactionModel.id == transaction_id,
                )
            )
            if transaction_id
            else None
        )
        imported = (
            self.session.scalar(
                select(TransactionModel.import_id).where(
                    TransactionModel.company_id == row.company_id,
                    TransactionModel.id == journal.source_transaction_id,
                )
            )
            if journal and journal.source_transaction_id
            else None
        )
        imported = imported or (transaction.import_id if transaction else None)
        evidence = tuple(
            self.session.scalars(
                select(JournalEvidenceModel.evidence_id).where(
                    JournalEvidenceModel.company_id == row.company_id,
                    JournalEvidenceModel.journal_entry_id == (journal.id if journal else None),
                )
            )
        )
        paid = self.allocated(row.company_id, row.id, as_of)
        adjusted = row.original_amount + self.adjusted(row.company_id, row.id, as_of)
        return Obligation(
            id=row.id,
            company_id=row.company_id,
            counterparty_id=row.counterparty_id,
            counterparty_name=cp.display_name,
            origin_journal_id=row.origin_journal_id,
            origin_line_no=row.origin_line_no,
            account_id=row.account_id,
            original_amount=row.original_amount,
            outstanding_amount=adjusted - paid,
            currency_code=row.currency_code,
            due_date=row.due_date,
            status=target_status(adjusted, paid),
            version=row.version,
            origin_date=row.recognized_date or (journal.entry_date if journal else date.min),
            source_transaction_id=transaction_id,
            import_id=imported,
            evidence_ids=tuple(
                set(evidence)
                | ({transaction.evidence_id} if transaction and transaction.evidence_id else set())
            ),
            source_invoice_id=row.source_invoice_id,
            opening_reference_code=row.opening_reference_code,
        )

    def get(
        self, company_id: UUID, resource_id: UUID, as_of: date, *, lock: bool = False
    ) -> Obligation | None:
        query = select(self.model).where(
            self.model.company_id == company_id, self.model.id == resource_id
        )
        if lock:
            query = query.with_for_update()
        row = cast(ReceivableModel | PayableModel | None, self.session.scalar(query))
        return self._read(row, as_of) if row else None

    def list(self, company_id: UUID, as_of: date) -> list[Obligation]:
        rows = self.session.execute(
            select(self.model, JournalModel, CounterpartyModel, TransactionModel.import_id)
            .join(
                JournalModel,
                (JournalModel.id == self.model.origin_journal_id)
                & (JournalModel.company_id == company_id),
            )
            .join(
                CounterpartyModel,
                (CounterpartyModel.id == self.model.counterparty_id)
                & (CounterpartyModel.company_id == company_id),
            )
            .outerjoin(
                TransactionModel,
                (TransactionModel.id == JournalModel.source_transaction_id)
                & (TransactionModel.company_id == company_id),
            )
            .where(self.model.company_id == company_id, JournalModel.entry_date <= as_of)
            .order_by(self.model.due_date, self.model.id)
        ).all()
        paid: dict[UUID, Decimal] = {
            key: amount
            for key, amount in self.session.execute(
                select(
                    getattr(self.allocation, self.target_column),
                    func.sum(self.allocation.allocated_amount),
                )
                .join(self.header, getattr(self.allocation, self.header_column) == self.header.id)
                .where(
                    self.allocation.company_id == company_id,
                    self.header.company_id == company_id,
                    self.header.status != "DRAFT",
                    getattr(self.header, self.date_column) <= as_of,
                    ~self._posted_reversal(as_of),
                )
                .group_by(getattr(self.allocation, self.target_column))
            ).all()
        }
        for target_id, amount in self.session.execute(self._application_amounts(company_id, as_of)):
            if target_id is not None:
                paid[target_id] = paid.get(target_id, Decimal(0)) + amount
        evidence: dict[UUID, list[UUID]] = {}
        for journal_id, evidence_id in self.session.execute(
            select(JournalEvidenceModel.journal_entry_id, JournalEvidenceModel.evidence_id).where(
                JournalEvidenceModel.company_id == company_id
            )
        ):
            evidence.setdefault(journal_id, []).append(evidence_id)
        result = [
            Obligation(
                id=row.id,
                company_id=company_id,
                counterparty_id=row.counterparty_id,
                counterparty_name=cp.display_name,
                origin_journal_id=row.origin_journal_id,
                origin_line_no=row.origin_line_no,
                account_id=row.account_id,
                original_amount=row.original_amount,
                outstanding_amount=row.original_amount - paid.get(row.id, Decimal(0)),
                currency_code=row.currency_code,
                due_date=row.due_date,
                status=target_status(row.original_amount, paid.get(row.id, Decimal(0))),
                version=row.version,
                origin_date=journal.entry_date,
                source_transaction_id=journal.source_transaction_id,
                import_id=import_id,
                evidence_ids=tuple(evidence.get(journal.id, [])),
                opening_reference_code=row.opening_reference_code,
            )
            for row, journal, cp, import_id in rows
        ]
        # Invoice 원천은 전표 승인 전에도 보조부에서 조회합니다.
        result = [
            self._read(cast(ReceivableModel | PayableModel, row), as_of)
            if row.source_invoice_id
            else value
            for value, (row, _journal, _cp, _import) in zip(result, rows, strict=True)
        ]
        result.extend(
            self._read(cast(ReceivableModel | PayableModel, row), as_of)
            for row in self.session.scalars(
                select(self.model).where(
                    self.model.company_id == company_id,
                    self.model.origin_journal_id.is_(None),
                    self.model.recognized_date <= as_of,
                )
            )
        )
        return result

    def origin(self, company: UUID, journal: UUID, line_no: int) -> Obligation | None:
        row = cast(
            ReceivableModel | PayableModel | None,
            self.session.scalar(
                select(self.model)
                .where(
                    self.model.company_id == company,
                    self.model.origin_journal_id == journal,
                    self.model.origin_line_no == line_no,
                )
                .with_for_update()
            ),
        )
        return self._read(row, date.max) if row else None

    def add(
        self,
        company: UUID,
        journal: UUID,
        line_no: int,
        counterparty: UUID,
        account: UUID,
        amount: Decimal,
        due: date,
    ) -> UUID:
        resource = uuid4()
        self.session.add(
            self.model(
                id=resource,
                company_id=company,
                counterparty_id=counterparty,
                origin_journal_id=journal,
                origin_line_no=line_no,
                account_id=account,
                original_amount=amount,
                outstanding_amount=amount,
                currency_code="KRW",
                due_date=due,
                status="OPEN",
                version=1,
            )
        )
        self.session.flush()
        return resource

    def opening_items(self, company: UUID, opening_import: UUID) -> builtins.list[Obligation]:
        rows = self.session.scalars(
            select(self.model)
            .where(
                self.model.company_id == company,
                self.model.opening_balance_import_id == opening_import,
            )
            .order_by(self.model.opening_source_row_key)
        )
        return [self._read(cast(ReceivableModel | PayableModel, row), date.max) for row in rows]

    def add_opening(
        self,
        company: UUID,
        opening_import: UUID,
        journal: UUID,
        row_key: str,
        reference: str,
        counterparty: UUID,
        account: UUID,
        amount: Decimal,
        due: date,
        recognized: date,
    ) -> UUID:
        resource = uuid4()
        self.session.add(
            self.model(
                id=resource,
                company_id=company,
                counterparty_id=counterparty,
                origin_journal_id=journal,
                opening_balance_import_id=opening_import,
                opening_source_row_key=row_key,
                opening_reference_code=reference,
                recognized_date=recognized,
                account_id=account,
                original_amount=amount,
                outstanding_amount=amount,
                currency_code="KRW",
                due_date=due,
                status="OPEN",
                version=1,
            )
        )
        self.session.flush()
        return resource

    def refresh(self, company: UUID, resource: UUID) -> None:
        row = cast(
            ReceivableModel | PayableModel | None,
            self.session.scalar(
                select(self.model)
                .where(self.model.company_id == company, self.model.id == resource)
                .with_for_update()
            ),
        )
        assert row is not None
        paid = self.allocated(company, resource, date.max)
        adjusted = row.original_amount + self.adjusted(company, resource, date.max)
        row.outstanding_amount = adjusted - paid
        row.status = target_status(adjusted, paid)
        row.version += 1
        from datetime import UTC, datetime

        row.updated_at = datetime.now(UTC)
        self.session.flush()

    def adjusted(self, company: UUID, target: UUID, as_of: date) -> Decimal:
        model = ObligationAdjustmentModel
        return self.session.scalar(
            select(
                func.coalesce(
                    func.sum(
                        case(
                            (model.adjustment_type == "DEBIT_NOTE", model.amount),
                            else_=-model.amount,
                        )
                    ),
                    0,
                )
            ).where(
                model.company_id == company,
                getattr(model, self.target_column) == target,
                model.effective_date <= as_of,
            )
        ) or Decimal(0)

    def invoice_source(self, company: UUID, transaction: UUID) -> Obligation | None:
        row = self.session.scalar(
            select(self.model)
            .where(
                self.model.company_id == company, self.model.source_transaction_id == transaction
            )
            .with_for_update()
        )
        return self._read(cast(ReceivableModel | PayableModel, row), date.max) if row else None

    def add_invoice(
        self,
        company: UUID,
        invoice: UUID,
        transaction: UUID,
        counterparty: UUID,
        account: UUID,
        amount: Decimal,
        due: date,
        recognized: date,
    ) -> UUID:
        resource = uuid4()
        self.session.add(
            self.model(
                id=resource,
                company_id=company,
                source_invoice_id=invoice,
                source_transaction_id=transaction,
                recognized_date=recognized,
                counterparty_id=counterparty,
                account_id=account,
                original_amount=amount,
                outstanding_amount=amount,
                due_date=due,
                currency_code="KRW",
                status="OPEN",
                version=1,
            )
        )
        self.session.flush()
        return resource

    def adjust(
        self, company: UUID, target: UUID, note: UUID, kind: str, amount: Decimal, effective: date
    ) -> None:
        from datetime import UTC, datetime

        self.session.add(
            ObligationAdjustmentModel(
                id=uuid4(),
                company_id=company,
                document_note_id=note,
                adjustment_type=kind,
                amount=amount,
                effective_date=effective,
                created_at=datetime.now(UTC),
                **{self.target_column: target},
            )
        )
        self.session.flush()
        self.refresh(company, target)

    def attach_journal(self, company: UUID, target: UUID, journal: UUID, line_no: int) -> None:
        row = self.session.scalar(
            select(self.model)
            .where(self.model.company_id == company, self.model.id == target)
            .with_for_update()
        )
        assert row is not None
        typed_row = cast(ReceivableModel | PayableModel, row)
        typed_row.origin_journal_id, typed_row.origin_line_no = journal, line_no
        typed_row.version += 1
        self.session.flush()
