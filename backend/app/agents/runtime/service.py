"""짧은 제품 트랜잭션과 긴 Graph 실행을 분리합니다."""

import re
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.types import Command
from pydantic import BaseModel, ConfigDict, ValidationError

from app.agents.graphs.accounting_question import AccountingQuestionState, build_accounting_question
from app.agents.graphs.bookkeeping import BookkeeperState, HumanDecision, build_bookkeeper
from app.agents.graphs.period_team import PeriodTeamState, build_period_team
from app.agents.runtime.controller import AccountingAnswer
from app.contracts.access_errors import InvalidInput, StateConflict
from app.core.digests import digest
from app.identity.users.domain.entities import Principal
from app.jobs.application.runtime import RuntimeAudit
from app.jobs.domain.runtime import RunRead
from app.llm.gateway import LLMGateway
from app.tools.approved_reports import ApprovedReportInput, ApprovedReportResult, ApprovedSetInput
from app.tools.comparatives import ComparisonReadiness
from app.tools.contracts import Result, ToolContext
from app.tools.registry import ToolRegistry
from app.tools.reporting import ClosingData


class AgentProposalLine(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: UUID
    account_code: str
    account_name: str
    debit_amount: Decimal
    credit_amount: Decimal


class AgentProposalPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: UUID
    transaction_id: UUID
    run_version: int
    source_version: int
    entry_date: date
    description: str
    lines: tuple[AgentProposalLine, ...]
    evidence_count: int
    controller_verdict: str


class _CandidateLine(BaseModel):
    account_id: UUID
    debit_amount: Decimal
    credit_amount: Decimal


class _CandidateJournal(BaseModel):
    entry_date: date
    description: str
    lines: tuple[_CandidateLine, ...]
    evidence_ids: tuple[UUID, ...]


class _CandidateAccount(BaseModel):
    id: UUID
    account_code: str
    account_name: str


class AgentRuntime:
    def __init__(
        self,
        registry: ToolRegistry,
        gateway: LLMGateway,
        audit: RuntimeAudit,
        checkpoints: Callable[[str], AbstractContextManager[BaseCheckpointSaver[Any]]],
    ) -> None:
        self.registry, self.gateway, self.audit, self.checkpoints = (
            registry,
            gateway,
            audit,
            checkpoints,
        )

    def start(self, actor: Principal, company: UUID, transaction: UUID, key: str) -> RunRead:
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,100}", key):
            raise InvalidInput()
        context = ToolContext(actor, company)
        self.registry.execute(
            "accounting.get_transaction", {"transaction_id": transaction}, context
        )
        run = self.audit.create(
            actor,
            company,
            transaction,
            self.gateway.provider.code,
            self.gateway.provider.model,
            key,
            digest({"transaction_id": str(transaction), "graph_version": "1"}),
        )
        if run.status in ("WAITING_FOR_INPUT", "COMPLETED", "BLOCKED"):
            return run
        if not self.audit.claim(actor, company, run.id):
            return self.audit.get(actor, company, run.id)
        return self._drive(actor, company, run)

    def preview(self, actor: Principal, company: UUID, run_id: UUID) -> AgentProposalPreview:
        """Expose only the validated proposal fields, never the raw Graph checkpoint."""
        run = self.audit.reviewable(actor, company, run_id)
        assert run.transaction_id is not None
        with self.checkpoints(run.graph_thread_id) as saver:
            saved = saver.get_tuple({"configurable": {"thread_id": run.graph_thread_id}})
        if saved is None:
            raise StateConflict()
        try:
            values = saved.checkpoint["channel_values"]
            if values["transaction_id"] != str(run.transaction_id) or values["company_id"] != str(
                company
            ):
                raise StateConflict()
            journal = _CandidateJournal.model_validate(values["proposed_journal"])
            accounts = {
                account.id: account
                for item in values["account_candidates"]
                for account in (_CandidateAccount.model_validate(item),)
            }
            source_version = int(values["source"]["version"])
            lines = tuple(
                AgentProposalLine(
                    account_id=line.account_id,
                    account_code=accounts[line.account_id].account_code,
                    account_name=accounts[line.account_id].account_name,
                    debit_amount=line.debit_amount,
                    credit_amount=line.credit_amount,
                )
                for line in journal.lines
            )
        except (KeyError, TypeError, ValueError, ValidationError):
            raise StateConflict() from None
        if len(lines) < 2 or sum((line.debit_amount for line in lines), Decimal(0)) != sum(
            (line.credit_amount for line in lines), Decimal(0)
        ):
            raise StateConflict()
        return AgentProposalPreview(
            run_id=run.id,
            transaction_id=run.transaction_id,
            run_version=run.version,
            source_version=source_version,
            entry_date=journal.entry_date,
            description=journal.description,
            lines=lines,
            evidence_count=len(journal.evidence_ids),
            controller_verdict=run.controller_verdict or "REVIEW",
        )

    def closing_submission_proposal(
        self, actor: Principal, company: UUID, period_id: UUID
    ) -> Result[ClosingData]:
        context = ToolContext(actor, company)
        self.registry.authorize(context, "period.close")
        return Result[ClosingData].model_validate(
            self.registry.execute(
                "closing.readiness", {"period_id": period_id}, context
            ).model_dump()
        )

    def ask(
        self, actor: Principal, company: UUID, period_id: UUID, question: str, key: str
    ) -> RunRead:
        question = question.strip()
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,100}", key) or not 1 <= len(question) <= 500:
            raise InvalidInput()
        # 회사 범위 Period를 먼저 확인해 다른 회사 FK를 통한 존재 누출을 막습니다.
        self.registry.execute(
            "closing.readiness", {"period_id": period_id}, ToolContext(actor, company)
        )
        run = self.audit.create_query(
            actor,
            company,
            period_id,
            question,
            self.gateway.provider.code,
            self.gateway.provider.model,
            key,
            digest({"period_id": str(period_id), "question": question, "graph_version": "2"}),
        )
        if run.status in ("COMPLETED", "BLOCKED"):
            return run
        if not self.audit.claim(actor, company, run.id):
            return self.audit.get(actor, company, run.id)
        context = ToolContext(actor, company, run.id)
        try:
            graph = build_accounting_question(self.registry, self.gateway, context, self.audit)
            state: AccountingQuestionState = {
                "question": question,
                "period_id": str(period_id),
            }
            result = graph.invoke(state)
            if result["controller_verdict"] == "BLOCK":
                self.audit.finish(context, "BLOCKED", "FINALIZING", "BLOCK")
            else:
                answer = AccountingAnswer.model_validate(result["answer"])
                self.audit.finish(
                    context,
                    "COMPLETED",
                    "FINALIZING",
                    "PASS",
                    answer_text=answer.text,
                    answer_amount=answer.amount,
                    answer_resource_id=answer.resource_id,
                    answer_source_digest=answer.source_digest,
                )
        except Exception as error:
            self.audit.finish(
                context, "FAILED", "FAILED", error=getattr(error, "code", "AGENT_RUNTIME_FAILED")
            )
        return self.audit.get(actor, company, run.id)

    def review_period(self, actor: Principal, company: UUID, period_id: UUID, key: str) -> RunRead:
        """Closing·AR·AP 읽기를 분리해 실행하고 Controller가 출처를 검증합니다."""
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,100}", key):
            raise InvalidInput()
        scope = ToolContext(actor, company)
        for permission in ("period.read", "receivable.read", "payable.read"):
            self.registry.authorize(scope, permission)
        # 다른 회사 기간은 Run을 생성하기 전에 거부합니다.
        self.registry.execute("closing.readiness", {"period_id": period_id}, scope)
        run = self.audit.create_query(
            actor,
            company,
            period_id,
            "기간 공동 검토",
            self.gateway.provider.code,
            self.gateway.provider.model,
            key,
            digest({"period_id": str(period_id), "graph_version": "team-1"}),
            graph_name="accounting_team_period_review",
        )
        if run.status in ("COMPLETED", "BLOCKED"):
            return run
        if not self.audit.claim(actor, company, run.id):
            return self.audit.get(actor, company, run.id)
        context = ToolContext(actor, company, run.id)
        try:
            graph = build_period_team(self.registry, context, self.audit)
            result = graph.invoke(PeriodTeamState(period_id=str(period_id)))
            verdict = result["controller_verdict"]
            if verdict == "BLOCK":
                self.audit.finish(
                    context, "BLOCKED", "FINALIZING", verdict, error="TEAM_SOURCE_CONFLICT"
                )
            else:
                answer = AccountingAnswer.model_validate(result["answer"])
                self.audit.finish(
                    context,
                    "COMPLETED",
                    "FINALIZING",
                    verdict,
                    answer_text=answer.text,
                    answer_resource_id=answer.resource_id,
                    answer_source_digest=answer.source_digest,
                )
        except Exception as error:
            self.audit.finish(
                context, "FAILED", "FAILED", error=getattr(error, "code", "AGENT_RUNTIME_FAILED")
            )
        return self.audit.get(actor, company, run.id)

    def review_comparison(
        self,
        actor: Principal,
        company: UUID,
        period_id: UUID,
        comparison_period_id: UUID,
        key: str,
    ) -> RunRead:
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,100}", key):
            raise InvalidInput()
        arguments: dict[str, object] = {
            "period_id": str(period_id),
            "comparison_period_id": str(comparison_period_id),
        }
        scope = ToolContext(actor, company)
        code = "financial_statement.comparison_readiness"
        self.registry.execute(code, arguments, scope)
        run = self.audit.create_query(
            actor,
            company,
            period_id,
            "비교 재무제표 검토",
            "deterministic",
            "application-service",
            key,
            digest({**arguments, "workflow": "comparison-review-1"}),
            graph_name="accounting_comparison_review",
        )
        if run.status in ("COMPLETED", "BLOCKED") or not self.audit.claim(actor, company, run.id):
            return self.audit.get(actor, company, run.id)
        context = ToolContext(actor, company, run.id)
        step = self.audit.begin_step(context, "comparison_readiness")
        context = ToolContext(actor, company, run.id, step)
        try:
            result = Result[ComparisonReadiness].model_validate(
                self.registry.execute(code, arguments, context).model_dump()
            )
            ready = result.data.status == "READY"
            self.audit.finish_step(context, "SUCCEEDED")
            self.audit.finish(
                context,
                "COMPLETED",
                "FINALIZING",
                "PASS" if ready else "REVIEW",
                answer_text=(
                    "당기·전기 BS/IS 원천을 확인했습니다. "
                    "비교 재무제표 화면에서 생성·재분류 근거를 검토하고 "
                    "독립 Reviewer에게 승인을 요청하세요."
                    if ready
                    else "비교 검토가 차단됐습니다: " + ", ".join(result.data.reasons)
                )
                + " INTERNAL_VALIDATION_ONLY",
                answer_resource_id=period_id,
                answer_source_digest=result.data.source_digest,
            )
        except Exception as error:
            code = getattr(error, "code", "AGENT_RUNTIME_FAILED")
            self.audit.finish_step(context, "FAILED", code)
            self.audit.finish(context, "FAILED", "FAILED", error=code)
        return self.audit.get(actor, company, run.id)

    def export_approved_report(
        self, actor: Principal, company: UUID, payload: ApprovedSetInput, key: str
    ) -> RunRead:
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,100}", key):
            raise InvalidInput()
        scope = ToolContext(actor, company)
        for permission in (
            "period.read",
            "financial_statement.read",
            "report.generate",
            "report.export",
        ):
            self.registry.authorize(scope, permission)
        comparison = isinstance(payload, ApprovedReportInput)
        action = "export_approved_comparison" if comparison else "export_approved_set"
        if isinstance(payload, ApprovedReportInput):
            self.registry.execute(
                "financial_statement.comparison_readiness",
                {
                    "period_id": str(payload.period_id),
                    "comparison_period_id": str(payload.comparison_period_id),
                },
                scope,
            )
        arguments = payload.model_dump(mode="json")
        run = self.audit.create_query(
            actor,
            company,
            payload.period_id,
            "승인 비교 보고서 Export" if comparison else "승인 재무제표 세트 Export",
            "deterministic",
            "application-service",
            key,
            digest({"workflow": "approved-export-1", "target": arguments}),
            graph_name="accounting_approved_report_export",
        )
        if run.status in ("COMPLETED", "BLOCKED") or not self.audit.claim(actor, company, run.id):
            return self.audit.get(actor, company, run.id)
        context = ToolContext(actor, company, run.id, invocation_id=run.id, human_confirmed=True)
        step = self.audit.begin_step(context, action)
        context = ToolContext(actor, company, run.id, step, run.id, True)
        try:
            result = Result[ApprovedReportResult].model_validate(
                self.registry.execute(f"reports.{action}", arguments, context).model_dump()
            )
            self.audit.finish_step(context, "SUCCEEDED")
            self.audit.finish(
                context,
                "COMPLETED",
                "FINALIZING",
                "PASS",
                answer_text=(
                    "승인 revision의 보고서를 생성했습니다. "
                    "Report Center에서 다운로드하세요. INTERNAL_VALIDATION_ONLY"
                ),
                answer_resource_id=result.data.report_run_id,
                answer_source_digest=result.data.source_digest,
            )
        except Exception as error:
            code = getattr(error, "code", "AGENT_RUNTIME_FAILED")
            self.audit.finish_step(context, "FAILED", code)
            self.audit.finish(context, "FAILED", "FAILED", error=code)
        return self.audit.get(actor, company, run.id)

    def resume(
        self,
        actor: Principal,
        company: UUID,
        run_id: UUID,
        expected_version: int,
        decision: HumanDecision,
    ) -> RunRead:
        run = self.audit.get(actor, company, run_id)
        if run.status != "WAITING_FOR_INPUT":
            raise StateConflict()
        if not self.audit.claim(actor, company, run.id, expected_version):
            raise StateConflict()
        return self._drive(actor, company, run, decision)

    def _drive(
        self, actor: Principal, company: UUID, run: RunRead, decision: HumanDecision | None = None
    ) -> RunRead:
        context = ToolContext(actor, company, run.id)
        assert run.transaction_id is not None
        try:
            with self.checkpoints(run.graph_thread_id) as saver:
                graph = build_bookkeeper(self.registry, self.gateway, context, self.audit, saver)
                config: RunnableConfig = {
                    "configurable": {"thread_id": run.graph_thread_id},
                    "recursion_limit": 20,
                }
                initial: BookkeeperState = {
                    "run_id": str(run.id),
                    "thread_id": run.graph_thread_id,
                    "company_id": str(company),
                    "principal_id": str(actor.user_id),
                    "transaction_id": str(run.transaction_id),
                    "validation_errors": [],
                }
                incoming: Command[Any] | BookkeeperState | None = (
                    Command(resume=decision.model_dump())
                    if decision
                    else (None if saver.get_tuple(config) is not None else initial)
                )
                result = graph.invoke(incoming, config=config)
                waiting = bool(result.get("__interrupt__"))
                verdict = result.get("controller_verdict")
                status = (
                    "WAITING_FOR_INPUT"
                    if waiting
                    else "BLOCKED"
                    if verdict == "BLOCK"
                    else "COMPLETED"
                )
                resource = result.get("result_journal_id")
                self.audit.finish(
                    context,
                    status,
                    "HUMAN_REVIEW" if waiting else "FINALIZING",
                    verdict,
                    UUID(resource) if resource else None,
                    result.get("error_code"),
                )
        except Exception as error:
            # 예외 원문에는 Provider 입력/접속정보가 포함될 수 있어 코드만 기록합니다.
            code = getattr(error, "code", "AGENT_RUNTIME_FAILED")
            self.audit.finish(context, "FAILED", "FAILED", error=code)
        return self.audit.get(actor, company, run.id)
