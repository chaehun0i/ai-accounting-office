# 같은 세션에서 관리 항목의 정의와 값 변경을 처리해 일부만 저장되는 일을 막는다.
from typing import Self

from app.accounting.dimensions.infrastructure.repository import DimensionRepository
from app.accounting.infrastructure.unit_of_work import MasterSQLAlchemyUnitOfWork


class DimensionSQLAlchemyUnitOfWork(MasterSQLAlchemyUnitOfWork):
    dimensions: DimensionRepository

    def __enter__(self) -> Self:
        super().__enter__()
        self.dimensions = DimensionRepository(self.session)
        return self
