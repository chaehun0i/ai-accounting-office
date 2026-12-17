# 마감 원천 검사와 기간 상태 변경에 같은 데이터베이스 세션을 사용한다.
from typing import Self
from uuid import UUID

from sqlalchemy import select

from app.accounting.periods.infrastructure.models import PeriodModel
from app.assets.infrastructure.repository import AssetRepository
from app.closing.infrastructure.repository import ClosingRepository
from app.finance.banking.infrastructure.unit_of_work import BankingSQLAlchemyUnitOfWork


class ClosingSQLAlchemyUnitOfWork(BankingSQLAlchemyUnitOfWork):
    closing: ClosingRepository
    assets: AssetRepository

    def __enter__(self) -> Self:
        super().__enter__()
        self.assets = AssetRepository(self.session)
        self.closing = ClosingRepository(self.session)
        return self

    def lock_period(self, company_id: UUID, period_id: UUID) -> None:
        self.session.scalar(
            select(PeriodModel)
            .where(PeriodModel.company_id == company_id, PeriodModel.id == period_id)
            .with_for_update()
        )
