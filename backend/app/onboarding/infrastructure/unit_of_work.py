# 초기 설정 단계 변경과 관련 가져오기 기록을 한 작업 단위로 묶는다.
from typing import Self

from app.accounting.infrastructure.unit_of_work import MasterSQLAlchemyUnitOfWork
from app.intake.infrastructure.repository import ImportRepository
from app.onboarding.infrastructure.repository import OnboardingRepository


class OnboardingSQLAlchemyUnitOfWork(MasterSQLAlchemyUnitOfWork):
    onboarding: OnboardingRepository
    imports: ImportRepository

    def __enter__(self) -> Self:
        super().__enter__()
        self.onboarding = OnboardingRepository(self.session)
        self.imports = ImportRepository(self.session)
        return self
