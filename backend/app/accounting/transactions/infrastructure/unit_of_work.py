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
