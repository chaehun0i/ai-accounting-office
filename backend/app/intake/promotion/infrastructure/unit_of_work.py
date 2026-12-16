# 거래 생성과 가져오기 행의 연결 기록을 함께 저장해 중복 승격을 방지한다.
from typing import Self

from app.accounting.transactions.infrastructure.unit_of_work import TransactionSQLAlchemyUnitOfWork
from app.intake.infrastructure.repository import ImportRepository
from app.intake.promotion.infrastructure.repository import PromotionRepository


class PromotionSQLAlchemyUnitOfWork(TransactionSQLAlchemyUnitOfWork):
    imports: ImportRepository
    promotions: PromotionRepository

    def __enter__(self) -> Self:
        super().__enter__()
        self.imports = ImportRepository(self.session)
        self.promotions = PromotionRepository(self.session)
        return self
