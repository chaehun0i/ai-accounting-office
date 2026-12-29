"""개인·법인 장부 검토용 재고 근거. 기존 수불부와 GL 대사를 참조한다."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.digests import value_digest
from app.inventory.ledger import ledger
from app.inventory.models import Movement
from app.tax.contracts import Check, Preparation, Sheet

INVENTORY_READ = frozenset({"inventory.read", "journal.read", "ledger.read"})
BALANCES = "재고 수불·평가"
MOVEMENTS = "재고 전표 근거"
RECONCILIATION = "재고 GL 대사"
INVENTORY_SHEETS = frozenset({BALANCES, MOVEMENTS, RECONCILIATION})


def restrict_inventory(source: Preparation, permissions: tuple[str, ...]) -> None:
    if not INVENTORY_READ.issubset(permissions):
        source.sheets = tuple(
            sheet for sheet in source.sheets if sheet.title not in INVENTORY_SHEETS
        )


def attach_inventory(session: Session, company: UUID, source: Preparation) -> None:
    period = source.period
    report = ledger(session, company, period.period_start, period.period_end)
    if not report["checks"]:
        source.checks += (Check(code="TAX_INVENTORY_UNAVAILABLE", severity="WARN"),)
        return

    # 요약의 기초에는 이전 입출고가 포함되므로 기간 전 입력자도 자기 검토를 할 수 없다.
    authors = session.scalars(
        select(Movement.created_by)
        .distinct()
        .where(Movement.company_id == company, Movement.occurred_on <= period.period_end)
    )
    source.source_authors = tuple(sorted(set(source.source_authors).union(authors)))
    source.checks += (Check(code="TAX_INVENTORY_SCOPE", severity="WARN"),)
    if not report["balances"]:
        source.checks += (Check(code="TAX_INVENTORY_NO_MOVEMENTS", severity="WARN"),)
    if report["issues"]:
        source.checks += (
            Check(
                code="TAX_INVENTORY_REVIEW",
                severity="WARN",
            ),
        )
    elif report["balances"]:
        source.checks += (Check(code="TAX_INVENTORY_MATCHED", severity="PASS"),)

    def rows(section: str, keys: tuple[str, ...]) -> tuple[tuple[str, ...], ...]:
        return tuple(
            tuple(str(entry[key]) if entry[key] is not None else "" for key in keys)
            for entry in report[section]
        )

    source.sheets += (
        Sheet(
            title=BALANCES,
            columns=(
                "품목",
                "창고",
                "평가법",
                "단위",
                "기초 수량",
                "기초 금액",
                "입고 수량",
                "입고 금액",
                "출고 수량",
                "출고 금액",
                "기말 수량",
                "기말 평가액",
            ),
            rows=rows(
                "balances",
                (
                    "item",
                    "warehouse",
                    "method",
                    "unit",
                    "opening",
                    "opening_amount",
                    "received",
                    "received_amount",
                    "issued",
                    "issued_amount",
                    "closing",
                    "closing_amount",
                ),
            ),
        ),
        Sheet(
            title=MOVEMENTS,
            columns=(
                "수불 ID",
                "발생일",
                "품목",
                "창고",
                "유형",
                "수량",
                "금액",
                "원전표 ID",
                "회계 전표 ID",
                "증빙 ID",
                "기표 상태",
            ),
            rows=rows(
                "rows",
                (
                    "id",
                    "day",
                    "item",
                    "warehouse",
                    "kind",
                    "quantity",
                    "amount",
                    "source",
                    "journal",
                    "evidence",
                    "status",
                ),
            ),
        ),
        Sheet(
            title=RECONCILIATION,
            columns=("계정 ID", "기말 평가액", "GL 잔액", "차이"),
            rows=rows("checks", ("account", "amount", "gl", "difference")),
        ),
    )
    source.source_digest = value_digest((source.source_digest, report["digest"]))
