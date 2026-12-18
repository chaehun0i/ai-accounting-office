"""검토한 세무 사실만 내보낸다. 원장 금액과 재합산하지 않는다."""

from datetime import datetime
from uuid import UUID

from app.reporting.center.render import ReportDocument
from app.tax.contracts import Preparation, Vat, Withholding
from app.tax.models import TaxPreparationEventModel as Event


def detail(row: Vat | Withholding) -> tuple[str, ...]:
    # 사용자 자유 입력(사유·규칙 참조), 인적사항은 외부 전달 파일에 복사하지 않는다.
    common = (
        str(row.id),
        str(row.revision),
        str(row.transaction_id),
        str(row.transaction_version),
        str(row.evidence_id or ""),
        row.source_digest,
    )
    if isinstance(row, Vat):
        return (
            *common,
            row.direction,
            row.tax_category,
            str(row.supply_amount),
            str(row.tax_amount),
            row.deductible_status,
        )
    return (
        *common,
        str(row.payment_date),
        row.income_type,
        str(row.gross_amount),
        str(row.taxable_base),
        str(row.withholding_tax),
        str(row.local_tax),
        str(row.net_amount),
    )


def document(
    source: Preparation, company: UUID, generated_at: datetime, review: Event, format: str
) -> ReportDocument:
    summary = (
        (
            ("매출 공급가액 / 세액", str(source.sales_supply), str(source.output_tax)),
            ("매입 공급가액 / 전체 세액", str(source.purchase_supply), str(source.purchase_tax)),
            ("공제대상 매입세액", str(source.deductible_input_tax), ""),
        )
        if source.period.tax_type == "VAT"
        else (
            ("원천세 합계", str(source.withholding_tax), ""),
            ("지방세 합계", str(source.local_tax), ""),
            ("순지급 합계", str(source.net_payments), ""),
        )
    )
    vat = source.period.tax_type == "VAT"
    facts = source.vat_items if vat else source.withholding_items
    metadata = (
        ("명세 버전", "2"),
        (
            "집계 범위",
            "등록된 부가세 거래" if vat else "등록된 지급 거래 · 전체 지급 모집단 미검증",
        ),
        ("등록 건수", str(len(facts))),
        ("증빙 미연결 건수", str(sum(f.evidence_id is None for f in facts))),
        ("검토 범위", "원천 확인 기록 · 신고 승인 아님"),
        ("용도", "세무신고용 확정 서식이 아닌 검토자료"),
        ("회사", str(company)),
        ("세무 기간 ID", str(source.period.id)),
        ("기간", f"{source.period.period_start} ~ {source.period.period_end}"),
        ("유형", source.period.tax_type),
        ("검증 상태", source.status),
        ("원천 digest", source.source_digest),
        ("검토 기록", str(review.id)),
        ("검토자", str(review.actor_id)),
        ("생성 시점", generated_at.isoformat()),
    )
    columns: tuple[str, ...] = ("사실 ID", "차수", "거래 ID", "거래 버전", "증빙 ID", "거래 digest")
    columns += (
        ("입출금", "과세 구분", "공급가액", "세액", "공제 상태")
        if vat
        else ("지급일", "소득 유형", "총지급", "과세표준", "원천세", "지방세", "순지급")
    )
    # 사실 단위 경고를 거래 옆에 표시한다. 미분류 거래와 기간 전체 경고는 체크리스트에 남긴다.
    by_source: dict[UUID, list[str]] = {}
    for check in source.checks:
        if check.source_id and check.severity != "PASS":
            by_source.setdefault(check.source_id, []).append(check.code)
    columns += ("관련 검사 코드",)
    details = (
        tuple((*detail(f), ", ".join(by_source.get(f.id, []))) for f in facts)
        if format != "PDF"
        else ()
    )
    profiles = tuple(("세무 프로필", str(profile), "") for profile in source.profile_ids)
    checks = tuple((c.code, str(c.source_id or ""), c.severity, c.guidance) for c in source.checks)
    if format == "CSV":
        # 행 유형으로 명세와 집계를 분리한다. 모든 행은 같은 열 수를 가진다.
        blank = ("",) * len(columns)
        return ReportDocument(
            metadata,
            ("행 유형", "항목", "원천 / 값", "상태 / 값", "확인 사항", *columns),
            (
                *(("요약", *s, "", *blank) for s in (*summary, *profiles)),
                *(("상세", "", "", "", "", *r) for r in details),
                *(("검증", *c, *blank) for c in checks),
            ),
        )
    head = ("항목", "원천 / 값", "상태 / 값")
    if format == "XLSX":
        return ReportDocument(
            metadata,
            head,
            (*summary, *profiles),
            (
                ("부가세 거래" if vat else "원천세 지급", columns, details),
                ("전달 체크리스트", ("검사", "원천 ID", "상태", "확인 사항"), checks),
            ),
        )
    rows: list[tuple[str, ...]] = []
    for fact in source.vat_items:
        rows.extend(
            (
                ("VAT", str(fact.id), f"{fact.direction} · {fact.tax_category}"),
                ("공급가액 / 세액", str(fact.supply_amount), str(fact.tax_amount)),
                ("매입 공제 상태", fact.deductible_status, ""),
                *provenance(fact),
            )
        )
    for payment in source.withholding_items:
        rows.extend(
            (
                ("지급", str(payment.id), f"{payment.income_type} · {payment.payment_date}"),
                ("총지급 / 순지급", str(payment.gross_amount), str(payment.net_amount)),
                ("원천세 / 지방세", str(payment.withholding_tax), str(payment.local_tax)),
                *provenance(payment),
            )
        )
    # PDF는 긴 원천 식별자와 조치 문구를 별도 줄에 표시한다.
    return ReportDocument(
        metadata,
        head,
        (*summary, *profiles, *rows),
        (
            (
                "전달 체크리스트",
                ("검사", "원천 ID", "상태"),
                tuple(line for c in checks for line in (c[:3], ("확인 사항", c[3], ""))),
            ),
        ),
    )


def provenance(fact: Vat | Withholding) -> tuple[tuple[str, ...], ...]:
    return (
        ("거래", str(fact.transaction_id), f"version {fact.transaction_version}"),
        ("증빙", str(fact.evidence_id or ""), f"fact revision {fact.revision}"),
        ("거래 digest", fact.source_digest, ""),
    )
