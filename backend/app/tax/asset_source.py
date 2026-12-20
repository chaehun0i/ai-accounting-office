"""기간 말 원장 대사와 직접 연결된 자산을 세무 검토용으로만 투영한다."""

from datetime import timedelta
from uuid import UUID

from sqlalchemy.orm import Session

from app.accounting.journals.infrastructure.repository import JournalRepository
from app.accounting.periods.infrastructure.repository import PeriodRepository
from app.assets.application.service import reconciliation
from app.assets.infrastructure.repository import AssetRepository
from app.core.digests import digest
from app.tax.contracts import Check, Preparation, Sheet

ASSET_READ = frozenset(
    {"asset.read", "ledger.read", "journal.read", "evidence.read", "period.read"}
)


def attach_assets(session: Session, company: UUID, result: Preparation) -> None:
    period = result.period
    if period.tax_type == "WITHHOLDING":
        return
    vat = period.tax_type == "VAT"
    store = AssetRepository(session)
    journals = JournalRepository(session)
    assets = [
        a
        for a in store.list(company)
        if a.acquisition_date <= period.period_end
        and (not vat or a.acquisition_date >= period.period_start)
    ]
    issues = {"ASSET_SCOPE"}
    rows: list[tuple[str, ...]] = []
    versions: list[str] = []
    authors = set(result.source_authors)
    if not assets:
        issues.add("ASSET_EMPTY")
    if len({a.acquisition_journal_id for a in assets}) != len(assets):
        issues.add("ASSET_DUPLICATE")
    cursor = period.period_start
    for month in sorted(PeriodRepository(session).list(company), key=lambda m: m.start_date):
        if month.start_date < period.period_start or month.end_date > period.period_end:
            continue
        if cursor != month.start_date:
            issues.add("ASSET_PERIOD")
        cursor = month.end_date + timedelta(days=1)
        if not assets:
            continue
        report = reconciliation(store, company, month)
        versions.append(str(report["report_digest"]))
        codes = report["issues"]
        if isinstance(codes, list):
            issues.update(map(str, codes))
        posted = store.posted(company, month.end_date)
        run = store.run(company, month.id)
        lines = {item.fixed_asset_id: item for item in run.lines} if run else {}
        for a in assets:
            if a.acquisition_date > month.end_date:
                continue
            authors.add(a.created_by)
            origin = journals.get(company, a.acquisition_journal_id)
            if not origin or origin.status != "POSTED" or not origin.evidence_ids:
                issues.add("ASSET_EVIDENCE")
            line = lines.get(a.id)
            jid = line.proposed_journal_id if line else None
            journal = journals.get(company, jid) if jid else None
            amount = "미확인"
            if journal and store.is_reversed(company, journal.id, month.end_date):
                issues.add("ASSET_SOURCE_REVERSED")
            elif (
                line
                and journal
                and journal.status == "POSTED"
                and month.start_date <= journal.entry_date <= month.end_date
            ):
                amount = str(line.current_depreciation)
            elif line and not line.current_depreciation and not jid:
                amount = str(line.current_depreciation)
            elif a.in_service_date <= month.end_date:
                issues.add("DEPRECIATION_PENDING")
            acc = posted.get(a.id, 0)
            rows.append(
                (
                    str(month.end_date),
                    month.status,
                    str(a.id),
                    a.asset_code,
                    str(a.version),
                    str(a.acquisition_date),
                    str(a.acquisition_cost),
                    str(a.acquisition_journal_id),
                    str(origin.source_transaction_id or "") if origin else "",
                    ",".join(map(str, origin.evidence_ids)) if origin else "",
                    a.depreciation_method,
                    str(a.useful_life_months),
                    amount,
                    str(jid or ""),
                    journal.status if journal else "없음",
                    str(acc),
                    str(a.acquisition_cost - acc),
                    "차이" if report["differences"] else "일치",
                )
            )
    if cursor <= period.period_end:
        issues.add("ASSET_PERIOD")
    if rows:
        result.sheets += (
            Sheet(
                title="자산 취득·상각",
                columns=(
                    "월말",
                    "마감 상태",
                    "자산 ID",
                    "코드",
                    "버전",
                    "취득일",
                    "취득원가(반복 합산 금지)",
                    "취득 전표",
                    "원거래",
                    "증빙",
                    "방법",
                    "내용연수(월)",
                    "기표 상각비",
                    "상각 전표",
                    "전표 상태",
                    "누계액",
                    "장부금액",
                    "GL 대사",
                ),
                rows=tuple(rows),
            ),
        )
    result.source_authors = tuple(sorted(authors))
    result.checks += tuple(Check(code=c, severity="WARN") for c in sorted(issues))
    result.source_digest = digest(
        (
            result.source_digest,
            versions,
            rows,
            sorted(issues),
            [(str(a.id), a.version) for a in assets],
        )
    )
