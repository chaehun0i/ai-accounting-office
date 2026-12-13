"""Company-period Pilot evidence over existing accounting sources."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    select,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.closing.application.service import ClosingService
from app.companies.application.service import require_company
from app.contracts.access_errors import (
    InvalidInput,
    ResourceNotFound,
    StateConflict,
    VersionConflict,
)
from app.core.database.base import Base
from app.core.database.mixins import UUIDPrimaryKey
from app.core.digests import digest
from app.identity.users.domain.entities import Principal
from app.onboarding.infrastructure.models import OnboardingSessionModel
from app.reporting.cash_flow.unit_of_work import CashFlowUnitOfWork
from app.reporting.center.models import ReportArtifactModel, ReportRunModel
from app.reporting.center.service import ReportCenterService
from app.reporting.equity.service import _row
from app.reporting.statement_sets.models import StatementSetRevisionModel
from app.reporting.statement_sets.review import latest_review
from app.reporting.statement_sets.service import StatementSetService
from app.storage.domain.contracts import StorageUnavailable


def _event_read(event: PilotEvent) -> dict[str, object]:
    return {
        key: value
        for key, value in _row(event).items()
        if key not in {"fingerprint", "idempotency_key"}
    }


class PilotEvent(UUIDPrimaryKey, Base):
    __tablename__ = "accounting_pilot_events"
    company_id: Mapped[UUID] = mapped_column(ForeignKey("companies.id", ondelete="RESTRICT"))
    period_id: Mapped[UUID]
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    request_id: Mapped[UUID | None]
    report_id: Mapped[UUID | None]
    statement_id: Mapped[UUID | None]
    close_version: Mapped[int]
    source_digest: Mapped[str] = mapped_column(String(64))
    statement_digest: Mapped[str | None] = mapped_column(String(64))
    artifact_digest: Mapped[str | None] = mapped_column(String(64))
    fingerprint: Mapped[str] = mapped_column(String(64))
    idempotency_key: Mapped[str] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str] = mapped_column(String(1000))
    created_at: Mapped[datetime]
    __table_args__ = (
        Index("ix_accounting_pilot_history", "company_id", "period_id", "created_at"),
        UniqueConstraint("company_id", "id"),
        UniqueConstraint("company_id", "actor_id", "idempotency_key"),
        UniqueConstraint("company_id", "request_id"),
        ForeignKeyConstraint(
            ["company_id", "request_id"],
            ["accounting_pilot_events.company_id", "accounting_pilot_events.id"],
            ondelete="RESTRICT",
        ),
        *(
            ForeignKeyConstraint(
                ["company_id", field], [table + ".company_id", table + ".id"], ondelete="RESTRICT"
            )
            for field, table in (
                ("period_id", "accounting_periods"),
                ("report_id", "report_generation_runs"),
                ("statement_id", "statement_set_revisions"),
            )
        ),
        CheckConstraint(
            "(request_id IS NULL AND status IN ('BLOCKED','REVIEW_REQUIRED')) OR "
            "(request_id IS NOT NULL AND status IN ('PASS','REJECTED'))",
            name="status",
        ),
    )


class PilotBlocker(Base):
    __tablename__ = "accounting_pilot_blockers"
    event_id: Mapped[UUID] = mapped_column(
        ForeignKey("accounting_pilot_events.id", ondelete="RESTRICT"), primary_key=True
    )
    code: Mapped[str] = mapped_column(String(80), primary_key=True)


class PilotService:
    def __init__(self, statements: StatementSetService, reports: ReportCenterService) -> None:
        self.statements = statements
        self.reports = reports

    def inspect(
        self,
        uow: CashFlowUnitOfWork,
        actor: Principal,
        company: UUID,
        period_id: UUID,
        report_id: UUID | None,
    ) -> dict[str, Any]:
        period = ClosingService._period(uow, company, period_id)
        runs = uow.closing.runs(company, period_id)
        run = runs[0] if runs else None
        snapshot = ClosingService._snapshot(uow, company, period_id, run.id if run else None)
        blockers = {c.check_code for c in snapshot.checks if c.severity == "BLOCKER"}
        onboarding = uow.session.scalar(
            select(OnboardingSessionModel).where(OnboardingSessionModel.company_id == company)
        )
        if onboarding is None or onboarding.status != "COMPLETED":
            blockers.add("ONBOARDING_INCOMPLETE")
        revision = approval = artifact = None
        if period.status != "CLOSED":
            blockers.add("PERIOD_NOT_CLOSED")
        else:
            state = self.statements.collect(uow, company, period_id)
            blockers.update(state["issues"])
            if state["source_digest"] and not state["issues"]:
                revision = uow.session.scalar(
                    select(StatementSetRevisionModel).where(
                        StatementSetRevisionModel.company_id == company,
                        StatementSetRevisionModel.period_id == period_id,
                        StatementSetRevisionModel.snapshot_digest == state["source_digest"],
                    )
                )
                if revision:
                    approval = latest_review(uow, company, revision.id)
            if not revision or not approval or approval.status != "APPROVED":
                blockers.add("APPROVED_STATEMENT_SET_REQUIRED")
        if report_id is not None:
            report = uow.session.scalar(
                select(ReportRunModel).where(
                    ReportRunModel.id == report_id,
                    ReportRunModel.company_id == company,
                    ReportRunModel.period_id == period_id,
                )
            )
            if report is None:
                raise ResourceNotFound()
            if (
                revision is None
                or report.report_code != "FINANCIAL_STATEMENT_SET"
                or report.status != "COMPLETED"
                or report.close_version != period.close_version
                or report.statement_set_id != revision.statement_set_id
                or report.source_digest != revision.snapshot_digest
                or approval is None
                or approval.status != "APPROVED"
                or report.completed_at is None
                or report.completed_at < approval.created_at
            ):
                blockers.add("EXPORT_SOURCE_MISMATCH")
            else:
                artifact = uow.session.scalar(
                    select(ReportArtifactModel).where(
                        ReportArtifactModel.company_id == company,
                        ReportArtifactModel.run_id == report_id,
                    )
                )
                try:
                    _, downloaded = self.reports.download(actor, company, report_id)
                    if artifact is None or downloaded.file_sha256 != artifact.file_sha256:
                        blockers.add("EXPORT_ARTIFACT_UNVERIFIED")
                except (ResourceNotFound, StorageUnavailable):
                    blockers.add("EXPORT_ARTIFACT_UNVERIFIED")
        else:
            blockers.add("EXPORT_REQUIRED")
        identity = digest(
            (
                str(company),
                str(period_id),
                period.close_version,
                (str(onboarding.id), onboarding.version, onboarding.status) if onboarding else None,
                str(run.id) if run else None,
                run.run_version if run else None,
                snapshot.source_digest,
                revision.snapshot_digest if revision else None,
                str(approval.id) if approval else None,
                str(report_id),
                artifact.file_sha256 if artifact else None,
                sorted(blockers),
            )
        )
        return {
            "source_digest": identity,
            "close_version": period.close_version,
            "statement_id": revision.id if revision else None,
            "statement_digest": revision.snapshot_digest if revision else None,
            "artifact_digest": artifact.file_sha256 if artifact else None,
            "blockers": sorted(blockers),
        }

    def read(
        self,
        actor: Principal,
        company: UUID,
        period: UUID,
        report: UUID | None,
    ) -> dict[str, Any]:
        with self.statements.factory() as uow:
            self._authorize(uow, actor, company, "financial_statement.read")
            source = self.inspect(uow, actor, company, period, report)
            events = list(
                uow.session.scalars(
                    select(PilotEvent)
                    .where(
                        PilotEvent.company_id == company,
                        PilotEvent.period_id == period,
                    )
                    .order_by(PilotEvent.created_at.desc(), PilotEvent.id.desc())
                    .limit(100)
                )
            )
            blocks = list(
                uow.session.scalars(
                    select(PilotBlocker).where(PilotBlocker.event_id.in_([e.id for e in events]))
                )
            )
            return {
                **source,
                "events": [
                    _event_read(e)
                    | {"blockers": sorted(b.code for b in blocks if b.event_id == e.id)}
                    for e in events
                ],
                "actor_id": actor.user_id,
                "validation_scope": "INTERNAL_VALIDATION_ONLY",
                "customer_validation": "NOT_VERIFIED",
            }

    @staticmethod
    def _authorize(
        uow: CashFlowUnitOfWork, actor: Principal, company: UUID, permission: str
    ) -> None:
        require_company(uow, actor, company, "period.read")
        require_company(uow, actor, company, "report.download_history")
        require_company(uow, actor, company, permission)

    def record(
        self,
        actor: Principal,
        company: UUID,
        period: UUID,
        report: UUID | None,
        expected: str,
        request: UUID | None,
        accept: bool,
        reason: str,
        key: str,
    ) -> dict[str, object]:
        if not reason.strip():
            raise InvalidInput()
        with self.statements.factory() as uow:
            self._authorize(
                uow,
                actor,
                company,
                "financial_statement.approve" if request else "financial_statement.generate",
            )
            uow.lock_period(company, period)
            uow.lock_command(company, actor.user_id, "accounting_pilot.record", key)
            fingerprint = digest((str(period), str(report), expected, str(request), accept, reason))
            prior = uow.session.scalar(
                select(PilotEvent).where(
                    PilotEvent.company_id == company,
                    PilotEvent.actor_id == actor.user_id,
                    PilotEvent.idempotency_key == key,
                )
            )
            if prior:
                if prior.fingerprint != fingerprint:
                    raise StateConflict()
                return _event_read(prior)
            source = self.inspect(uow, actor, company, period, report)
            if source["source_digest"] != expected:
                raise VersionConflict()
            blockers = source.pop("blockers")
            status = "BLOCKED" if blockers else "REVIEW_REQUIRED"
            if request:
                original = uow.session.scalar(
                    select(PilotEvent).where(
                        PilotEvent.company_id == company,
                        PilotEvent.period_id == period,
                        PilotEvent.id == request,
                    )
                )
                if original is None:
                    raise ResourceNotFound()
                if (
                    original.actor_id == actor.user_id
                    or original.request_id is not None
                    or original.source_digest != expected
                    or original.report_id != report
                    or (accept and original.status != "REVIEW_REQUIRED")
                    or uow.session.scalar(
                        select(PilotEvent.id).where(
                            PilotEvent.company_id == company, PilotEvent.request_id == request
                        )
                    )
                    is not None
                ):
                    raise StateConflict()
                status = "PASS" if accept else "REJECTED"
            event = PilotEvent(
                id=uuid4(),
                company_id=company,
                period_id=period,
                actor_id=actor.user_id,
                request_id=request,
                report_id=report,
                fingerprint=fingerprint,
                idempotency_key=key,
                status=status,
                reason=reason,
                created_at=uow.now(),
                **source,
            )
            uow.session.add(event)
            uow.session.flush()
            uow.session.add_all([PilotBlocker(event_id=event.id, code=code) for code in blockers])
            uow.session.flush()
            return _event_read(event)
