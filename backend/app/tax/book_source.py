"""소득세·법인세의 장부 검토용 투영. 법정 조정액과 세액은 계산하지 않는다."""

from datetime import timedelta
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.accounting.accounts.infrastructure.models import AccountModel
from app.accounting.journals.infrastructure.repository import JournalRepository
from app.accounting.ledger.domain.entities import trial_balance
from app.accounting.ledger.infrastructure.repository import LedgerRepository
from app.accounting.periods.infrastructure.repository import PeriodRepository
from app.core.digests import value_digest
from app.reporting.financial_statements.infrastructure.repository import StatementRepository
from app.tax.asset_source import ASSET_READ, attach_assets
from app.tax.contracts import Check, Period, Preparation, Profile, Sheet, Vat, Withholding
from app.tax.payment_evidence import DETAIL_PERMISSIONS, linked_payments
from app.tax.repository import TaxRepository
from app.tax.rules import profile_coverage, source_digest

BOOK_TYPES = {"INCOME": "INDIVIDUAL_BUSINESS", "CORPORATE": "CORPORATION"}
BOOK_READ = (
    ASSET_READ
    | DETAIL_PERMISSIONS
    | {"trial_balance.read", "financial_statement.read", "transaction.read"}
)


def prepare_book(
    session: Session, company: UUID, period: Period, profiles: tuple[Profile, ...]
) -> Preparation:
    start, end = period.period_start, period.period_end
    selected = tuple(
        p
        for p in profiles
        if p.effective_from <= end and (not p.effective_to or p.effective_to >= start)
    )
    blocked = set()
    warnings = {"BOOK_LIMIT"}
    if not profile_coverage(selected, start, end) or any(
        p.taxpayer_type != BOOK_TYPES[period.tax_type] for p in selected
    ):
        blocked.add("BOOK_PROFILE")
    facts = LedgerRepository(session).facts(company, end)
    accounts = dict(
        session.execute(
            select(AccountModel.id, AccountModel.account_type).where(
                AccountModel.company_id == company
            )
        )
        .tuples()
        .all()
    )
    amounts = {k: Decimal(0) for k in ("ASSET", "LIABILITY", "EQUITY", "REVENUE", "EXPENSE")}
    rows = []
    # 시산표를 기간 전체에 한 번만 적용한다. 월별 잔액을 합산하지 않는다.
    for item in trial_balance(facts, start):
        kind = accounts[item.account_id]
        movement = item.period_debit - item.period_credit
        balance = item.ending_debit - item.ending_credit
        signed = movement if kind in ("REVENUE", "EXPENSE") else balance
        amounts[kind] += signed if kind in ("ASSET", "EXPENSE") else -signed
        rows.append(
            (
                str(item.account_id),
                item.account_code,
                item.account_name,
                kind,
                str(item.period_debit),
                str(item.period_credit),
                str(item.ending_debit),
                str(item.ending_credit),
            )
        )
    if not rows:
        blocked.add("BOOK_EMPTY")
    journals = JournalRepository(session)
    authors = {period.created_by}
    refs = []
    sources = []
    for jid in sorted({f.journal_id for f in facts}):
        j = journals.get(company, jid)
        if not j or j.status != "POSTED":
            blocked.add("BOOK_INVALID")
            continue
        authors.add(j.created_by)
        sources.append((j.id, j.version, j.evidence_ids))
        if j.entry_date < start:
            continue
        if not j.evidence_ids:
            warnings.add("BOOK_EVIDENCE")
        refs.append(
            (
                str(j.entry_date),
                str(j.id),
                str(j.version),
                str(j.source_transaction_id or ""),
                ",".join(map(str, j.evidence_ids)) or "미연결",
            )
        )
    cursor = start
    statements = StatementRepository(session)
    months = []
    revisions: list[tuple[UUID, int, int | str]] = []
    taxonomies = set()
    for month in sorted(PeriodRepository(session).list(company), key=lambda m: m.start_date):
        if month.end_date < start or month.start_date > end:
            continue
        if month.start_date != cursor or month.end_date > end:
            warnings.add("BOOK_GAP")
        cursor = month.end_date + timedelta(days=1)
        revisions.append((month.id, month.version, month.close_version))
        current = None
        if month.status == "CLOSED" and month.start_date >= start and month.end_date <= end:
            current = next(
                (
                    s
                    for s in statements.sets(company, month.id)
                    if s.close_version == month.close_version
                ),
                None,
            )
        else:
            warnings.add("BOOK_PROVISIONAL")
        cells = [str(month.end_date), month.status, str(month.close_version)]
        if current:
            taxonomies.add(current.taxonomy_id)
            revisions.append((current.id, current.taxonomy_version, current.trial_balance_digest))
            for kind, codes in (
                ("BALANCE_SHEET", ("ASSETS", "LIABILITIES", "EQUITY")),
                ("INCOME_STATEMENT", ("NET_PROFIT",)),
            ):
                view = statements.statement(company, current.id, kind)
                if view:
                    values = {line.line_code: str(line.current_amount) for line in view.lines}
                    if not set(codes) <= values.keys():
                        warnings.add("BOOK_STATEMENT")
                    cells.extend(
                        [
                            str(view.id),
                            view.status,
                            view.snapshot_digest,
                            *[values.get(k, "미확인") for k in codes],
                        ]
                    )
                else:
                    warnings.add("BOOK_STATEMENT")
                    cells.extend(["미확인"] * (3 + len(codes)))
        else:
            warnings.add("BOOK_STATEMENT")
            cells.extend(["미확인"] * 10)
        months.append(tuple(cells))
    if cursor <= end:
        warnings.add("BOOK_GAP")
    if len(taxonomies) > 1:
        warnings.add("BOOK_STATEMENT")
    summary = (
        ("수익", str(amounts["REVENUE"])),
        ("비용", str(amounts["EXPENSE"])),
        ("장부 손익", str(amounts["REVENUE"] - amounts["EXPENSE"])),
        ("기말 자산", str(amounts["ASSET"])),
        ("기말 부채", str(amounts["LIABILITY"])),
        ("기말 자본계정(손익 대체 전)", str(amounts["EQUITY"])),
    )
    sheets: tuple[Sheet, ...] = (
        Sheet(title="장부 요약", columns=("항목", "장부금액"), rows=summary if rows else ()),
        Sheet(
            title="계정별 시산표",
            columns=(
                "계정 ID",
                "코드",
                "계정",
                "유형",
                "기간 차변",
                "기간 대변",
                "기말 차변",
                "기말 대변",
            ),
            rows=tuple(rows),
        ),
        Sheet(
            title="기표 근거", columns=("일자", "전표", "버전", "거래", "증빙"), rows=tuple(refs)
        ),
        Sheet(
            title="월별 마감",
            columns=(
                "월말",
                "상태",
                "마감 차수",
                "BS",
                "BS 상태",
                "BS 해시",
                "자산",
                "부채",
                "자본",
                "IS",
                "IS 상태",
                "IS 해시",
                "순손익",
            ),
            rows=tuple(months),
        ),
    )
    # 기표 원거래와 직접 연결된 최신 사실만 참조한다. 정산액과 세무 금액은 합산하지 않는다.
    repo = TaxRepository(session)
    posted_ids = {entry.source_transaction_id for entry in facts if entry.entry_date >= start}
    txs = {t.id: t for t in repo.transactions(company, start, end) if t.id in posted_ids}
    links = []
    vat, withholding = repo.facts(company)
    related: tuple[Vat | Withholding, ...] = (*vat, *withholding)
    correction_proofs = []
    for fact in related:
        tx = txs.get(fact.transaction_id)
        if tx is None:
            continue
        authors.add(fact.created_by)
        stale = fact.source_digest != source_digest(tx)
        payments = [] if stale else linked_payments(session, company, end, fact, tx)
        if stale:
            warnings.add("BOOK_STALE")
        if not payments:
            warnings.add("PAYMENT_LINK_UNKNOWN")
        for proof in payments:
            warnings.update(proof.issues)
            if proof.applications or proof.reversal_date:
                correction_proofs.append(proof)
        links.append(
            (
                str(tx.id),
                str(tx.version),
                "VAT" if isinstance(fact, Vat) else "WITHHOLDING",
                str(fact.id),
                str(fact.revision),
                str(fact.evidence_id or "미연결"),
                "재검토" if stale else "거래 일치",
                ", ".join(str(p.origin_id) for p in payments if p.origin_id),
                ", ".join(str(p.settlement_id) for p in payments if p.settlement_id),
            )
        )
        revisions.append(
            (
                fact.id,
                fact.revision,
                value_digest(
                    [source_digest(tx), *[p.model_dump(exclude_defaults=True) for p in payments]]
                ),
            )
        )

    if not links:
        warnings.add("BOOK_NO_LINK")
    else:
        sheets = (
            *sheets,
            Sheet(
                title="거래·세무 참조",
                columns=(
                    "거래",
                    "버전",
                    "자료",
                    "사실",
                    "차수",
                    "증빙",
                    "거래 검증",
                    "채권·채무",
                    "정산",
                ),
                rows=tuple(links),
            ),
        )
    result = Preparation(
        period=period,
        profile_ids=tuple(p.id for p in selected),
        vat_items=(),
        withholding_items=(),
        sales_supply=None,
        purchase_supply=None,
        purchase_tax=None,
        output_tax=None,
        deductible_input_tax=None,
        vat_balance=None,
        withholding_tax=None,
        local_tax=None,
        net_payments=None,
        source_digest=value_digest(
            (
                company,
                period.model_dump(),
                [p.model_dump() for p in selected],
                sources,
                revisions,
                [s.model_dump() for s in sheets],
                sorted(warnings | blocked),
            )
        ),
        checks=tuple(
            Check(code=k, severity="BLOCK" if k in blocked else "WARN")
            for k in sorted(warnings | blocked)
        ),
        status="NEEDS_REVIEW",
        package_source_valid=not blocked,
        source_authors=tuple(sorted(authors)),
        sheets=sheets,
        payment_proofs=tuple(correction_proofs),
    )
    attach_assets(session, company, result)
    return result
