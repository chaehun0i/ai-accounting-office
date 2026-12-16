# 제표 원천을 읽고 확정본을 저장하는 동안 같은 세션을 사용한다.
from typing import Self

from app.closing.infrastructure.unit_of_work import ClosingSQLAlchemyUnitOfWork
from app.reporting.financial_statements.infrastructure.repository import StatementRepository


class ReportingSQLAlchemyUnitOfWork(ClosingSQLAlchemyUnitOfWork):
    statements: StatementRepository

    def __enter__(self) -> Self:
        super().__enter__()
        self.statements = StatementRepository(self.session)
        return self
