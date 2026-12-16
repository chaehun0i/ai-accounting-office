# 초대 상태 변경과 회사 구성원 등록을 한 트랜잭션으로 묶는다.
from typing import Self

from app.companies.infrastructure.unit_of_work import CompanySQLAlchemyUnitOfWork
from app.identity.invitations.infrastructure.repository import InvitationRepository


class InvitationSQLAlchemyUnitOfWork(CompanySQLAlchemyUnitOfWork):
    invitations: InvitationRepository

    def __enter__(self) -> Self:
        super().__enter__()
        self.invitations = InvitationRepository(self.session)
        return self
