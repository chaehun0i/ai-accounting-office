# 세무 사실 변경과 검토 이력 기록을 같은 세션에서 처리한다.
from typing import Self

from app.accounting.dimensions.infrastructure.repository import DimensionRepository
from app.accounting.transactions.infrastructure.unit_of_work import TransactionSQLAlchemyUnitOfWork
from app.finance.banking.infrastructure.repository import BankingRepository
from app.tax.repository import TaxRepository


class TaxUnitOfWork(TransactionSQLAlchemyUnitOfWork):
    tax: TaxRepository
    banking: BankingRepository
    dimensions: DimensionRepository

    def __enter__(self) -> Self:
        super().__enter__()
        self.tax = TaxRepository(self.session)
        self.banking = BankingRepository(self.session)
        self.dimensions = DimensionRepository(self.session)
        return self
