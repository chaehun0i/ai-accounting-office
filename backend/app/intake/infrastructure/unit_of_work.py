# 가져오기 상태와 행별 처리 결과를 같은 트랜잭션 안에서 변경한다.
from typing import Self

from app.companies.infrastructure.unit_of_work import CompanySQLAlchemyUnitOfWork
from app.evidence.infrastructure.repository import EvidenceRepository
from app.intake.infrastructure.repository import ImportRepository


class IntakeSQLAlchemyUnitOfWork(CompanySQLAlchemyUnitOfWork):
    imports: ImportRepository
    evidences: EvidenceRepository

    def __enter__(self) -> Self:
        super().__enter__()
        self.imports = ImportRepository(self.session)
        self.evidences = EvidenceRepository(self.session)
        return self
