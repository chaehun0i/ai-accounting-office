# 회사별 기초잔액 가져오기 이력과 상세 행을 함께 조회하고 저장한다.
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.accounting.journals.domain.entities import Journal
from app.accounting.opening_balances.infrastructure.models import (
    OpeningImportModel,
    OpeningLineModel,
)


class OpeningRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def existing(self, company: UUID, session_id: UUID) -> tuple[UUID, int, str] | None:
        row = self.session.execute(
            select(
                OpeningImportModel.journal_id,
                OpeningImportModel.source_version,
                OpeningImportModel.source_digest,
            ).where(
                OpeningImportModel.company_id == company,
                OpeningImportModel.onboarding_session_id == session_id,
            )
        ).one_or_none()
        return (row.journal_id, row.source_version, row.source_digest) if row else None

    def for_promotion(self, company: UUID, session_id: UUID) -> OpeningImportModel | None:
        return self.session.scalar(
            select(OpeningImportModel)
            .where(
                OpeningImportModel.company_id == company,
                OpeningImportModel.onboarding_session_id == session_id,
            )
            .with_for_update()
        )

    def add(
        self,
        journal: Journal,
        session_id: UUID,
        version: int,
        fingerprint: str,
        row_keys: tuple[str, ...],
        now: datetime,
    ) -> None:
        identifier = uuid4()
        self.session.add(
            OpeningImportModel(
                id=identifier,
                company_id=journal.company_id,
                onboarding_session_id=session_id,
                source_version=version,
                source_digest=fingerprint,
                as_of_date=journal.entry_date,
                journal_id=journal.id,
                created_by=journal.created_by,
                created_at=now,
            )
        )
        self.session.flush()
        for line, key in zip(journal.lines, row_keys, strict=True):
            self.session.add(
                OpeningLineModel(
                    id=uuid4(),
                    company_id=journal.company_id,
                    opening_balance_import_id=identifier,
                    source_row_key=key,
                    account_id=line.account_id,
                    counterparty_id=line.counterparty_id,
                    debit_amount=line.debit_amount,
                    credit_amount=line.credit_amount,
                )
            )
        self.session.flush()

    def evidence_ids(self, company: UUID, session_id: UUID) -> tuple[UUID, ...]:
        from app.intake.infrastructure.models import ImportEvidenceModel
        from app.onboarding.infrastructure.models import ValueHistoryModel, ValueModel

        imports: set[UUID | None] = set(
            self.session.scalars(
                select(ValueModel.source_import_id).where(
                    ValueModel.company_id == company,
                    ValueModel.session_id == session_id,
                    ValueModel.section_code == "Opening_Balances",
                    ValueModel.source_import_id.is_not(None),
                )
            )
        )
        imports.update(
            self.session.scalars(
                select(ValueHistoryModel.source_import_id)
                .join(
                    ValueModel,
                    (ValueModel.id == ValueHistoryModel.value_id)
                    & (ValueModel.company_id == company),
                )
                .where(
                    ValueHistoryModel.company_id == company,
                    ValueHistoryModel.session_id == session_id,
                    ValueModel.section_code == "Opening_Balances",
                    ValueHistoryModel.source_import_id.is_not(None),
                )
            )
        )
        return tuple(
            self.session.scalars(
                select(ImportEvidenceModel.evidence_id)
                .where(
                    ImportEvidenceModel.company_id == company,
                    ImportEvidenceModel.import_id.in_(imports),
                )
                .distinct()
                .order_by(ImportEvidenceModel.evidence_id)
            )
        )
