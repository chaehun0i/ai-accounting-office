# 보고서 생성 작업과 산출물 참조의 데이터베이스 변경을 함께 처리한다.
from typing import Self

from app.reporting.cash_flow.unit_of_work import CashFlowUnitOfWork
from app.reporting.center.repository import ReportRunRepository


class ReportCenterUnitOfWork(CashFlowUnitOfWork):
    report_runs: ReportRunRepository

    def __enter__(self) -> Self:
        super().__enter__()
        self.report_runs = ReportRunRepository(self.session)
        return self
