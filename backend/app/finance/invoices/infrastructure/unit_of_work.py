# 문서 상태와 연계 거래가 따로 확정되지 않도록 같은 세션을 공유한다.
from typing import Self

from app.finance.invoices.infrastructure.repository import DocumentRepository
from app.finance.settlements.infrastructure.unit_of_work import FinanceSQLAlchemyUnitOfWork


class DocumentSQLAlchemyUnitOfWork(FinanceSQLAlchemyUnitOfWork):
    documents: DocumentRepository

    def __enter__(self) -> Self:
        super().__enter__()
        self.documents = DocumentRepository(self.session)
        return self
