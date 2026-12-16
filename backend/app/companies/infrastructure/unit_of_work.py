# 회사 정보와 구성원 권한 변경을 하나의 작업 단위 안에서 처리한다.
from typing import Self

from app.companies.infrastructure.repository import CompanyRepository
from app.identity.infrastructure.unit_of_work import IdentitySQLAlchemyUnitOfWork


class CompanySQLAlchemyUnitOfWork(IdentitySQLAlchemyUnitOfWork):
    companies: CompanyRepository

    def __enter__(self) -> Self:
        super().__enter__()
        self.companies = CompanyRepository(self.session)
        return self
