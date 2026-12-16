# 현금흐름 원천과 적용 정책을 같은 세션에서 읽고 생성 결과를 함께 저장한다.
from typing import Self

from app.reporting.cash_flow.repository import CashFlowRepository
from app.reporting.cash_flow.snapshot_repository import CashSnapshotRepository
from app.reporting.financial_statements.infrastructure.unit_of_work import (
    ReportingSQLAlchemyUnitOfWork,
)


class CashFlowUnitOfWork(ReportingSQLAlchemyUnitOfWork):
    cash_flow: CashFlowRepository
    cash_snapshots: CashSnapshotRepository

    def __enter__(self) -> Self:
        super().__enter__()
        self.cash_flow = CashFlowRepository(self.session)
        self.cash_snapshots = CashSnapshotRepository(self.session)
        return self
