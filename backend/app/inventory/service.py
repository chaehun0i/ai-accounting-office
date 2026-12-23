"""기표된 매입은 다시 기표하지 않고 매출원가만 독립 승인할 초안으로 인계한다."""

from collections.abc import Callable
from datetime import date
from decimal import Decimal
from hashlib import sha256
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select

from app.accounting.journals.application.service import validate_journal
from app.accounting.journals.domain.entities import Journal, JournalLine
from app.accounting.journals.domain.errors import AccountingError
from app.assets.infrastructure.unit_of_work import AssetSQLAlchemyUnitOfWork as Work
from app.companies.application.service import require_company
from app.contracts.access_errors import ResourceNotFound, StateConflict, VersionConflict
from app.core.digests import value_digest
from app.identity.users.domain.entities import Principal
from app.inventory.contracts import Entry, Location, Product
from app.inventory.ledger import ledger
from app.inventory.models import Download, Item, Movement, Warehouse
from app.inventory.valuation import Stock
from app.reporting.center.render import ReportDocument, render


def visible(row: Item | Warehouse | Movement) -> dict[str, Any]:
    return {
        k: getattr(row, k)
        for k in row.__table__.columns.keys()
        if k not in ("request_key", "fingerprint")
    }


def account_type(u: Work, c: UUID, identifier: UUID) -> str:
    a = u.accounts.get(company_id=c, resource_id=identifier)
    if not a or a.status != "ACTIVE" or not a.posting_allowed:
        raise ResourceNotFound()
    return a.account_type


def require_read(u: Work, actor: Principal, c: UUID) -> None:
    for code in ("inventory.read", "ledger.read", "journal.read"):
        require_company(u, actor, c, code)


def replay[T: Item | Warehouse | Movement](
    u: Work, model: type[T], c: UUID, user: UUID, key: str, fp: str
) -> T | None:
    row = u.session.scalar(
        select(model).where(
            model.company_id == c, model.created_by == user, model.request_key == key
        )
    )
    if row and row.fingerprint != fp:
        raise StateConflict()
    return row


class InventoryService:
    def __init__(self, factory: Callable[[], Work]) -> None:
        self.factory = factory

    def masters(self, actor: Principal, c: UUID, items: bool) -> list[dict[str, Any]]:
        with self.factory() as u:
            require_read(u, actor, c)
            if items:
                return [
                    visible(v)
                    for v in u.session.scalars(
                        select(Item).where(Item.company_id == c).order_by(Item.code)
                    )
                ]
            return [
                visible(v)
                for v in u.session.scalars(
                    select(Warehouse).where(Warehouse.company_id == c).order_by(Warehouse.code)
                )
            ]

    def register(self, actor: Principal, c: UUID, key: str, data: Location) -> dict[str, Any]:
        with self.factory() as u:
            require_company(u, actor, c, "inventory.manage")
            u.dimensions.lock_scope(c)
            fp = value_digest(data.model_dump())
            model: type[Item] | type[Warehouse] = Item if isinstance(data, Product) else Warehouse
            existing = replay(u, model, c, actor.user_id, key, fp)
            if existing:
                return visible(existing)
            if u.session.scalar(
                select(model.id).where(model.company_id == c, model.code == data.code)
            ):
                raise StateConflict()
            if isinstance(data, Product) and (
                account_type(u, c, data.inventory_account_id) != "ASSET"
                or account_type(u, c, data.cost_account_id) != "EXPENSE"
            ):
                raise AccountingError(
                    "INVENTORY_ACCOUNT_INVALID", "재고자산과 매출원가 계정을 확인하세요."
                )
            row = model(
                id=uuid4(),
                created_at=u.now(),
                created_by=actor.user_id,
                company_id=c,
                request_key=key,
                fingerprint=fp,
                **data.model_dump(),
            )
            u.session.add(row)
            return visible(row)

    def move(self, actor: Principal, c: UUID, key: str, data: Entry) -> dict[str, Any]:
        with self.factory() as u:
            for code in ("inventory.manage", "journal.read", "journal.propose"):
                require_company(u, actor, c, code)
            item = u.session.scalar(
                select(Item).where(Item.company_id == c, Item.id == data.item_id)
            )
            source = u.journals.get(c, data.source_id)
            if (
                not item
                or not source
                or not u.session.scalar(
                    select(Warehouse.id).where(
                        Warehouse.company_id == c, Warehouse.id == data.warehouse_id
                    )
                )
            ):
                raise ResourceNotFound()
            period_id = source.accounting_period_id
            u.lock_period(c, period_id)
            u.lock_accounts(c, (item.inventory_account_id, item.cost_account_id))
            u.dimensions.lock_scope(c)
            fp = value_digest(data.model_dump())
            old = replay(u, Movement, c, actor.user_id, key, fp)
            if old:
                return visible(old)
            period = u.periods.get(company_id=c, resource_id=period_id)
            if not period or period.status != "OPEN":
                raise AccountingError("PERIOD_NOT_OPEN", "열린 회계기간에서만 등록하세요.", 409)
            if source.version != data.expected_version:
                raise VersionConflict()
            if (
                source.status != "POSTED"
                or source.source_type not in ("MANUAL", "TRANSACTION", "OPENING")
                or u.assets.is_reversed(c, source.id)
            ):
                raise StateConflict()
            if u.session.scalar(
                select(Movement.id).where(Movement.company_id == c, Movement.source_id == source.id)
            ):
                raise StateConflict()
            if (
                account_type(u, c, item.inventory_account_id) != "ASSET"
                or account_type(u, c, item.cost_account_id) != "EXPENSE"
            ):
                raise StateConflict()
            history = u.session.scalars(
                select(Movement)
                .where(
                    Movement.company_id == c,
                    Movement.item_id == item.id,
                    Movement.warehouse_id == data.warehouse_id,
                )
                .order_by(Movement.sequence)
            ).all()
            stock = Stock(item.method)
            for m in history:
                j = u.journals.get(c, m.journal_id)
                if (
                    not j
                    or m.occurred_on > source.entry_date
                    or u.assets.is_reversed(c, m.source_id)
                    or u.assets.is_reversed(c, m.journal_id)
                ):
                    raise StateConflict()
                if j.status == "REJECTED":
                    continue
                if j.status != "POSTED":
                    raise AccountingError(
                        "INVENTORY_PENDING", "이전 출고 전표의 승인을 완료하세요.", 409
                    )
                if m.kind == "RECEIPT":
                    stock.receive(m.quantity, m.amount)
                elif stock.issue(m.quantity) != m.amount:
                    raise StateConflict()
            now = u.now()
            lines = [line for line in source.lines if line.account_id == item.inventory_account_id]
            journal_id = source.id
            if data.kind == "RECEIPT":
                if len(lines) != 1 or lines[0].debit_amount <= 0:
                    raise AccountingError(
                        "INVENTORY_SOURCE_INVALID", "재고자산 차변 한 건을 선택하세요."
                    )
                amount = lines[0].debit_amount
            else:
                if (
                    lines
                    or any(line.account_id == item.cost_account_id for line in source.lines)
                    or not any(
                        line.credit_amount and account_type(u, c, line.account_id) == "REVENUE"
                        for line in source.lines
                    )
                ):
                    raise AccountingError(
                        "INVENTORY_SALE_INVALID", "매출원가가 포함되지 않은 매출 전표를 선택하세요."
                    )
                amount = stock.issue(data.quantity)
                journal_id = uuid4()
                draft = Journal(
                    id=journal_id,
                    company_id=c,
                    accounting_period_id=period_id,
                    entry_date=source.entry_date,
                    description=f"매출원가 {item.code}",
                    source_type="INVENTORY",
                    proposal_origin="DETERMINISTIC",
                    status="DRAFT",
                    version=1,
                    created_by=actor.user_id,
                    created_at=now,
                    updated_at=now,
                    lines=(
                        JournalLine(
                            id=uuid4(),
                            line_no=1,
                            account_id=item.cost_account_id,
                            debit_amount=amount,
                            credit_amount=Decimal(0),
                        ),
                        JournalLine(
                            id=uuid4(),
                            line_no=2,
                            account_id=item.inventory_account_id,
                            debit_amount=Decimal(0),
                            credit_amount=amount,
                        ),
                    ),
                )
                validate_journal(u, draft)
                u.journals.add(draft)
                u.session.flush()
            move = Movement(
                id=uuid4(),
                company_id=c,
                created_at=now,
                created_by=actor.user_id,
                request_key=key,
                fingerprint=fp,
                sequence=len(history) + 1,
                item_id=item.id,
                warehouse_id=data.warehouse_id,
                kind=data.kind,
                quantity=data.quantity.quantize(Decimal("0.0001")),
                amount=amount.quantize(Decimal("0.0001")),
                occurred_on=source.entry_date,
                source_id=source.id,
                journal_id=journal_id,
            )
            u.session.add(move)
            return visible(move)

    def report(self, actor: Principal, c: UUID, start: date, end: date) -> dict[str, Any]:
        if start > end:
            raise StateConflict()
        with self.factory() as u:
            require_read(u, actor, c)
            u.dimensions.lock_scope(c)
            return ledger(u.session, c, start, end)

    def download(
        self, actor: Principal, c: UUID, start: date, end: date, expected: str, fmt: str
    ) -> tuple[bytes, str, str]:
        with self.factory() as u:
            require_read(u, actor, c)
            require_company(u, actor, c, "report.export")
            u.dimensions.lock_scope(c)
            report = ledger(u.session, c, start, end)
            if start > end or report["digest"] != expected:
                raise StateConflict()
            details: list[tuple[str, str, str]] = []
            for name, label in (
                ("balances", "수불"),
                ("layers", "기말 원가층"),
                ("rows", "거래"),
                ("checks", "대사"),
            ):
                for index, row in enumerate(report[name], 1):
                    details.extend(
                        (f"{label} {index}", key, str(value))
                        for key, value in row.items()
                        if value is not None
                    )
            doc = ReportDocument(
                metadata=(
                    ("회사", str(c)),
                    ("기간", f"{start} ~ {end}"),
                    ("원천", expected),
                    (
                        "검토",
                        ", ".join(report["issues"]) or ("대사 일치" if details else "자료 없음"),
                    ),
                ),
                columns=("명세", "항목", "값"),
                rows=tuple(details),
            )
            data, mime, ext = render(doc, fmt)
            u.session.add(
                Download(
                    id=uuid4(),
                    company_id=c,
                    created_by=actor.user_id,
                    created_at=u.now(),
                    as_of=end,
                    fingerprint=expected,
                    file_hash=sha256(data).hexdigest(),
                    format=fmt,
                )
            )
            return data, mime, ext
