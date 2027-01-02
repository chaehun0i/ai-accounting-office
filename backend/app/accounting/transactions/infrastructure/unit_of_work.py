# 거래와 연결된 회계 원천을 같은 세션에서 확인해 변경 도중의 불일치를 방지한다.
from typing import Self
from uuid import UUID

from sqlalchemy import select

from app.accounting.infrastructure.unit_of_work import MasterSQLAlchemyUnitOfWork
from app.accounting.transactions.infrastructure.repository import TransactionRepository
from app.evidence.infrastructure.models import EvidenceModel
from app.intake.infrastructure.models import ImportModel


class TransactionSQLAlchemyUnitOfWork(MasterSQLAlchemyUnitOfWork):
    transactions: TransactionRepository

    def __enter__(self) -> Self:
        super().__enter__()
        self.transactions = TransactionRepository(self.session)
        return self

    def reference_exists(self, company_id: UUID, kind: str, resource_id: UUID) -> bool:
        if kind == "settlement_application_dependency":
            from app.finance.settlements.infrastructure.models import (
                CollectionModel,
                PaymentModel,
                SettlementApplicationModel,
            )

            app = SettlementApplicationModel
            collections = select(CollectionModel.id).where(
                CollectionModel.company_id == company_id,
                CollectionModel.journal_entry_id == resource_id,
            )
            payments = select(PaymentModel.id).where(
                PaymentModel.company_id == company_id, PaymentModel.journal_entry_id == resource_id
            )
            return (
                self.session.scalar(
                    select(app.id)
                    .where(
                        app.company_id == company_id,
                        (app.journal_id == resource_id)
                        | app.collection_id.in_(collections)
                        | app.payment_id.in_(payments),
                    )
                    .limit(1)
                )
                is not None
            )
        if kind == "confirmed_settlement":
            from app.finance.settlements.infrastructure.models import CollectionModel, PaymentModel

            return any(
                self.session.scalar(
                    select(model.id).where(
                        model.company_id == company_id,
                        model.journal_entry_id == resource_id,
                        model.status != "DRAFT",
                    )
                )
                is not None
                for model in (CollectionModel, PaymentModel)
            )
        if kind == "inventory_return_dependency":
            from sqlalchemy.orm import aliased

            from app.inventory.models import Movement

            original = aliased(Movement)
            return (
                self.session.scalar(
                    select(Movement.id)
                    .join(original, Movement.original_move_id == original.id)
                    .where(
                        Movement.company_id == company_id,
                        original.company_id == company_id,
                        (original.source_id == resource_id)
                        | (original.journal_id == resource_id)
                        | (Movement.source_id == resource_id)
                        | (Movement.journal_id == resource_id),
                    )
                    .limit(1)
                )
                is not None
            )
        if kind == "inventory_transfer_dependency":
            from app.inventory.models import Movement, Transfer

            return (
                self.session.scalar(
                    select(Transfer.id)
                    .join(
                        Movement,
                        (Movement.company_id == Transfer.company_id)
                        & (Movement.item_id == Transfer.item_id)
                        & (Movement.warehouse_id == Transfer.from_warehouse_id)
                        & (Movement.occurred_on <= Transfer.occurred_on),
                    )
                    .where(
                        Transfer.company_id == company_id,
                        Transfer.approved_at.is_not(None),
                        (Movement.source_id == resource_id) | (Movement.journal_id == resource_id),
                    )
                    .limit(1)
                )
                is not None
            )
        if kind == "inventory_issue":
            from app.accounting.journals.infrastructure.models import JournalModel
            from app.inventory.models import Movement

            # 출고 제안 이후 매출이나 앞선 원가층이 역분개되면 그대로 승인할 수 없다.
            move = self.session.scalar(
                select(Movement).where(
                    Movement.company_id == company_id,
                    Movement.journal_id == resource_id,
                    Movement.kind.in_(
                        ("ISSUE", "COUNT_LOSS", "SCRAP", "SHRINKAGE", "SALES_RETURN")
                    ),
                )
            )
            if not move:
                return False
            scope = (
                Movement.company_id == company_id,
                Movement.item_id == move.item_id,
                Movement.warehouse_id == move.warehouse_id,
                Movement.sequence <= move.sequence,
            )
            origins = (
                select(Movement.source_id)
                .where(*scope)
                .union(select(Movement.journal_id).where(*scope))
            )
            return (
                self.session.scalar(
                    select(JournalModel.id).where(
                        JournalModel.company_id == company_id,
                        JournalModel.status == "POSTED",
                        JournalModel.reversal_of_id.in_(origins),
                    )
                )
                is None
            )
        if kind == "asset_journal":
            from app.accounting.journals.infrastructure.models import JournalModel
            from app.assets.infrastructure.models import DepreciationLineModel, FixedAssetModel

            # 상각 제안 후 취득이 역분개되었다면 과거 제안을 기표할 수 없다.
            origin = self.session.scalar(
                select(FixedAssetModel.acquisition_journal_id)
                .join(
                    DepreciationLineModel,
                    DepreciationLineModel.fixed_asset_id == FixedAssetModel.id,
                )
                .where(
                    DepreciationLineModel.company_id == company_id,
                    FixedAssetModel.company_id == company_id,
                    DepreciationLineModel.proposed_journal_id == resource_id,
                )
            )
            return (
                origin is not None
                and self.session.scalar(
                    select(JournalModel.id).where(
                        JournalModel.company_id == company_id,
                        JournalModel.reversal_of_id == origin,
                        JournalModel.status == "POSTED",
                    )
                )
                is None
            )
        if kind == "closing_journal":
            from app.closing.infrastructure.models import ClosingAdjustmentModel

            return (
                self.session.scalar(
                    select(ClosingAdjustmentModel.id).where(
                        ClosingAdjustmentModel.company_id == company_id,
                        ClosingAdjustmentModel.proposed_journal_id == resource_id,
                    )
                )
                is not None
            )
        model = EvidenceModel if kind == "evidence" else ImportModel
        return (
            self.session.scalar(
                select(model.id).where(model.company_id == company_id, model.id == resource_id)
            )
            is not None
        )

    def has_journal(self, company_id: UUID, transaction_id: UUID) -> bool:
        from app.accounting.journals.infrastructure.models import JournalModel

        return (
            self.session.scalar(
                select(JournalModel.id)
                .where(
                    JournalModel.company_id == company_id,
                    JournalModel.source_transaction_id == transaction_id,
                )
                .limit(1)
            )
            is not None
        )
