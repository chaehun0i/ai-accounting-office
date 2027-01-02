"""검토한 세무 사실만 내보낸다. 원장 금액과 재합산하지 않는다."""

from datetime import datetime
from uuid import UUID

from app.reporting.center.render import ReportDocument
from app.tax.contracts import Preparation, Vat, Withholding
from app.tax.inventory_source import BALANCES, OPERATIONS, RECONCILIATION
from app.tax.models import TaxPreparationEventModel as Event
from app.tax.reconciliation_source import LINKS, SOURCE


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
    source: Preparation,
    company: UUID,
    generated_at: datetime,
    review: Event,
    format: str,
    *,
    creator: UUID | None = None,
) -> ReportDocument:
    book = source.period.tax_type in ("INCOME", "CORPORATE")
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
    # CSV는 기존 열과 행 유형을 보존한다. 지급 근거는 검증 행으로만 전달한다.
    payment_rows: tuple[tuple[str, ...], ...] = tuple(
        (
            str(p.fact_id),
            p.kind,
            str(p.origin_id or ""),
            str(p.transaction_id or ""),
            str(p.counterparty_id or ""),
            str(p.origin_date or ""),
            str(p.origin_amount) if p.origin_amount is not None else "",
            str(p.origin_journal_id or ""),
            str(p.origin_version or ""),
            str(p.settlement_id or ""),
            str(p.settlement_version or ""),
            str(p.settlement_date or ""),
            str(p.payment_journal_id or ""),
            str(p.payment_transaction_id or ""),
            str(p.payment_amount) if p.payment_amount is not None else "",
            str(p.allocated) if p.allocated is not None else "",
            str(p.unapplied) if p.unapplied is not None else "",
            str(p.outstanding) if p.outstanding is not None else "",
            p.status,
            ", ".join(map(str, p.origin_evidence_ids)),
            ", ".join(map(str, p.evidence_ids)),
            ", ".join(map(str, p.reversal_ids)),
            ", ".join(p.issues),
            str(p.reversal_date or ""),
            " · ".join(f"{jid} / {day} / {amount}" for jid, day, amount in p.applications),
        )
        for p in source.payment_proofs
    )
    payment_columns: tuple[str, ...] = (
        "사실",
        "구분",
        "보조부",
        "원거래",
        "거래처",
        "발생일",
        "원금",
        "발생 전표",
        "원천 버전",
        "정산",
        "정산 버전",
        "정산일",
        "정산 전표",
        "지급 거래",
        "정산 총액",
        "확정 배분",
        "미배분",
        "기말 미결제",
        "정산 상태",
        "발생 증빙",
        "정산 증빙",
        "역분개",
        "검토 코드",
        "취소 유효일",
        "후속 배분 전표 / 적용일 / 금액",
    )
    corrections = any(p.reversal_date or p.applications for p in source.payment_proofs)
    if not corrections:
        payment_rows = tuple(row[:-2] for row in payment_rows)
        payment_columns = payment_columns[:-2]
    scope = (
        "정산 상세 권한 없음"
        if not source.payment_details_allowed
        else (
            "직접 연결 없음 · 미결제 판정 불가"
            if not payment_rows
            else "기간 말 직접 연결 · 정산 총액과 잔액은 반복 합산 금지"
        )
    )
    metadata: tuple[tuple[str, str], ...] = (
        ("명세 버전", "3" if corrections else "2"),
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
        ("생성자", str(creator) if creator else "미기록"),
        (
            "은행·카드",
            "거래일 기준 · 현재 대사 · 세무 합산 제외"
            if source.reconciliation_visible
            else "상세 권한 없음",
        ),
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
    summary_rows: tuple[tuple[str, str, str], ...] = (
        *summary,
        ("AR/AP 검토 범위", scope, "세무 귀속·공제 판단 제외"),
    )
    profiles = tuple(("세무 프로필", str(profile), "") for profile in source.profile_ids)
    checks = tuple((c.code, str(c.source_id or ""), c.severity, c.guidance) for c in source.checks)
    if book:
        # 장부 검토에는 세액 열을 생성하지 않는다. 기간 흐름과 기말 잔액의 기준을 구분한다.
        metadata = (
            ("명세 버전", "장부 2" if corrections else "장부 1"),
            ("범위", "기표 원장 · 미마감 포함 시 임시 자료 · 과세소득 아님"),
            *metadata[4:],
        )
        summary_rows = tuple(
            (r[0], r[1], "장부 기준")
            for sheet in source.sheets
            if sheet.title == "장부 요약"
            for r in sheet.rows
        )
        if format == "CSV":
            return ReportDocument(
                metadata,
                ("행 유형", "원천", "항목", "값"),
                (
                    *(
                        (sheet.title, row[0], label, value)
                        for sheet in source.sheets
                        for row in sheet.rows
                        for label, value in zip(sheet.columns, row, strict=True)
                    ),
                    *(
                        ("정산 정정", row[0], label, value)
                        for row in payment_rows
                        for label, value in zip(payment_columns[21:], row[21:], strict=True)
                        if value
                    ),
                    *(("검증", c[0], c[2], c[3]) for c in checks),
                ),
            )
    if format == "CSV":
        # 행 유형으로 명세와 집계를 분리한다. 모든 행은 같은 열 수를 가진다.
        blank = ("",) * len(columns)
        return ReportDocument(
            metadata,
            ("행 유형", "항목", "원천 / 값", "상태 / 값", "확인 사항", *columns),
            (
                *(("요약", *s, "", *blank) for s in (*summary_rows, *profiles)),
                *(("상세", "", "", "", "", *r) for r in details),
                *(("검증", *c, *blank) for c in checks),
                *(
                    (
                        "검증",
                        sheet.title,
                        row[0],
                        row[{SOURCE: 8, LINKS: 4}.get(sheet.title, -1)],
                        " · ".join(f"{k}={v}" for k, v in zip(sheet.columns, row, strict=True)),
                        *blank,
                    )
                    for sheet in source.sheets
                    for row in sheet.rows
                ),
                *(
                    (
                        "검증",
                        "AR_AP",
                        row[0],
                        row[18],
                        " · ".join(
                            f"{k}={v}" for k, v in zip(payment_columns, row, strict=True) if v
                        ),
                        *blank,
                    )
                    for row in payment_rows
                ),
            ),
        )
    head = ("항목", "원천 / 값", "상태 / 값")
    if format == "XLSX":
        return ReportDocument(
            metadata,
            head,
            (*summary_rows, *profiles),
            (
                *(
                    (("부가세 거래" if vat else "원천세 지급", columns, details),)
                    if not book
                    else ()
                ),
                *((("정산 근거", payment_columns, payment_rows),) if payment_rows else ()),
                *((sheet.title, sheet.columns, sheet.rows) for sheet in source.sheets),
                ("전달 체크리스트", ("검사", "원천 ID", "상태", "확인 사항"), checks),
            ),
        )
    rows: list[tuple[str, ...]] = []
    for sheet in source.sheets:
        rows.append((sheet.title, str(len(sheet.rows)), "회계상 명세"))
        if sheet.title in OPERATIONS:
            rows.extend((row[0], row[1], " / ".join(row[-3:-1])) for row in sheet.rows)
        if sheet.title == BALANCES:
            rows.extend(
                (f"{r[0]} · {r[1]}", f"기말 {r[10]} {r[3]}", f"평가액 {r[11]}") for r in sheet.rows
            )
        if sheet.title == RECONCILIATION:
            rows.extend((r[0], f"GL {r[2]}", f"차이 {r[3]}") for r in sheet.rows)
        if sheet.title == SOURCE:
            for kind in ("BANK", "CARD"):
                records = [r for r in sheet.rows if r[1] == kind]
                if records:
                    rows.append(
                        (
                            kind,
                            f"등록 {len(records)}건",
                            f"미대사·부분 등 {sum(r[8] != 'MATCHED' for r in records)}건",
                        )
                    )
                    rows.extend(
                        (r[0], r[8], r[7])
                        for r in records
                        if r[8] != "MATCHED" or r[7] != "CAPTURED"
                    )
        if sheet.title == "자산 취득·상각":
            for row in sheet.rows:
                rows.extend(
                    (
                        (row[0], row[2], row[-1]),
                        ("취득원가 / 기표 상각비", row[6], row[12]),
                        ("누계액 / 장부금액", row[15], row[16]),
                    )
                )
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
    for p in source.payment_proofs:
        rows.extend(
            (
                ("정산 연결", str(p.fact_id), p.kind),
                ("정산", str(p.settlement_id or "미연결"), p.status),
                (
                    "배분 / 잔액",
                    str(p.allocated) if p.allocated is not None else "미확정",
                    str(p.outstanding) if p.outstanding is not None else "미확인",
                ),
                ("정산 전표", str(p.payment_journal_id or ""), str(p.settlement_date or "")),
                *(
                    (("취소 유효일", str(p.reversal_date), ", ".join(map(str, p.reversal_ids))),)
                    if p.reversal_date
                    else ()
                ),
                *(
                    ("후속 배분", str(jid), f"{day} / {amount}")
                    for jid, day, amount in p.applications
                ),
            )
        )
    # PDF는 긴 원천 식별자와 조치 문구를 별도 줄에 표시한다.
    return ReportDocument(
        metadata,
        head,
        (*summary_rows, *profiles, *rows),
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
