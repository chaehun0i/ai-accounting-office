"""결제 원천은 세무 금액과 분리하고, 확정 대사만 잔액 계산에 반영한다."""

from collections import defaultdict
from datetime import UTC, datetime, time
from decimal import Decimal
from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.core.digests import value_digest
from app.finance.banking.infrastructure.models import BankTransactionModel, CardTransactionModel
from app.finance.reconciliation.domain.rules import reconciliation_status
from app.finance.reconciliation.infrastructure.models import ReconciliationMatchLineModel as Line
from app.finance.reconciliation.infrastructure.models import ReconciliationMatchModel as Match
from app.tax.contracts import Check, Preparation, Sheet

READ_SCOPE = frozenset(
    {"reconciliation.read", "transaction.read", "receivable.read", "payable.read"}
)
SOURCE = "은행·카드 원천"
LINKS = "대사 연결 이력"


def restrict_reconciliation(source: Preparation, permissions: tuple[str, ...]) -> None:
    source.reconciliation_visible = READ_SCOPE.issubset(permissions)
    source.sheets = tuple(
        s
        for s in source.sheets
        if (source.reconciliation_visible if s.title in (SOURCE, LINKS) else source.details_visible)
    )


def attach_reconciliation(session: Session, company: UUID, result: Preparation) -> None:
    # 원천 등록의 UTC 날짜 규약을 따른다. 기간 내 원천의 현재 대사 상태이지 마감 스냅샷이 아니다.
    start = datetime.combine(result.period.period_start, time.min, UTC)
    end = datetime.combine(result.period.period_end, time.max, UTC)
    checks: set[str] = set()
    sources: list[tuple[str, ...]] = []
    links: list[tuple[str, ...]] = []
    authors = set(result.source_authors)
    fact_ids = defaultdict(list)
    for fact in result.vat_items:
        fact_ids[("TRANSACTION", fact.transaction_id)].append(str(fact.id))
    for payment in result.withholding_items:
        fact_ids[("TRANSACTION", payment.transaction_id)].append(str(payment.id))
    for proof in result.payment_proofs:
        if proof.settlement_id:
            fact_ids[
                ("COLLECTION" if proof.kind == "AR" else "PAYMENT", proof.settlement_id)
            ].append(str(proof.fact_id))

    for kind, model in (("BANK", BankTransactionModel), ("CARD", CardTransactionModel)):
        # 원천 하나가 여러 거래로 나뉠 때도 명세에는 원금이 한 번만 나타나야 한다.
        query = (
            select(
                model.id,
                model.occurred_at,
                model.direction,
                model.amount,
                model.source_status,
                model.version,
                model.source_receipt_id,
                Line,
                Match,
            )
            .select_from(model)
            .outerjoin(
                Line,
                and_(
                    Line.company_id == company, Line.source_type == kind, Line.source_id == model.id
                ),
            )
            .outerjoin(
                Match, and_(Match.company_id == company, Match.id == Line.reconciliation_match_id)
            )
            .where(model.company_id == company, model.occurred_at.between(start, end))
            .order_by(model.occurred_at, model.id, Line.id)
        )
        totals: dict[UUID, Decimal] = defaultdict(Decimal)
        originals: dict[UUID, tuple[str, str, Decimal, str, int, UUID]] = {}
        for sid, when, direction, amount, state, version, receipt, line, match in session.execute(
            query
        ):
            originals[sid] = (
                when.astimezone(UTC).date().isoformat(),
                direction,
                amount,
                state,
                version,
                receipt,
            )
            if line is None:
                continue
            if match is None:
                checks.add("FINANCE_CONFLICT")
                continue
            authors.add(match.created_by)
            if match.status == "CONFIRMED":
                totals[sid] += line.amount
            elif match.status == "DRAFT":
                checks.add("FINANCE_PENDING")
            else:
                checks.add("FINANCE_RELEASED")
            facts = sorted(set(fact_ids[(line.target_type, line.target_id)]))
            links.append(
                (
                    str(sid),
                    kind,
                    str(match.id),
                    str(match.version),
                    match.status,
                    str(line.id),
                    line.target_type,
                    str(line.target_id),
                    str(line.target_version),
                    str(line.amount),
                    ", ".join(facts) if match.status == "CONFIRMED" else "",
                )
            )
        if not originals:
            checks.add(kind + "_UNAVAILABLE")
        for identifier, (day, flow, total, status, rev, receipt_id) in originals.items():
            applied = totals[identifier]
            if status != "CAPTURED":
                checks.add("FINANCE_STATUS")
            if not 0 <= applied <= total:
                checks.add("FINANCE_CONFLICT")
                label = "CONFLICT"
            else:
                label = reconciliation_status(
                    total, applied, review=status in {"AUTHORIZED", "CANCELLED", "REVERSED"}
                )
                if label != "MATCHED":
                    checks.add("FINANCE_OPEN")
            sources.append(
                (
                    str(identifier),
                    kind,
                    day,
                    flow,
                    str(total),
                    str(applied),
                    str(total - applied),
                    status,
                    label,
                    str(rev),
                    str(receipt_id),
                )
            )
    if sources:
        checks.add("FINANCE_SCOPE")
        result.sheets += (
            Sheet(
                title=SOURCE,
                columns=(
                    "원천 ID",
                    "구분",
                    "거래일",
                    "방향",
                    "원금",
                    "확정 대사",
                    "미대사",
                    "원천 상태",
                    "대사 상태",
                    "버전",
                    "접수 ID",
                ),
                rows=tuple(sources),
            ),
        )
    if links:
        result.sheets += (
            Sheet(
                title=LINKS,
                columns=(
                    "원천 ID",
                    "구분",
                    "대사 ID",
                    "버전",
                    "상태",
                    "배분 ID",
                    "대상",
                    "대상 ID",
                    "대상 차수",
                    "배분액",
                    "직접 연결된 세무 사실",
                ),
                rows=tuple(links),
            ),
        )
    result.source_authors = tuple(sorted(authors))
    result.checks += tuple(
        Check(code=code, severity="BLOCK" if code == "FINANCE_CONFLICT" else "WARN")
        for code in sorted(checks)
    )
    if "FINANCE_CONFLICT" in checks:
        result.package_source_valid = False
    if sources:
        result.source_digest = value_digest((result.source_digest, sources, links))
