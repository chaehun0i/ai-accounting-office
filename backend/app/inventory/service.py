"""기표된 매입은 다시 기표하지 않고 매출원가만 독립 승인할 초안으로 인계한다."""

from collections.abc import Callable
from datetime import date
from decimal import Decimal, localcontext
from hashlib import sha256
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select

from app.accounting.journals.application.service import validate_journal
from app.accounting.journals.domain.entities import Journal, JournalLine
from app.accounting.journals.domain.errors import AccountingError
from app.assets.infrastructure.unit_of_work import AssetSQLAlchemyUnitOfWork as Work
from app.companies.application.service import require_company
from app.contracts.access_errors import (
    AuthorizationDenied,
    ResourceNotFound,
    StateConflict,
    VersionConflict,
)
from app.core.digests import value_digest
from app.core.values import MONEY_QUANTUM, require_money
from app.finance.invoices.infrastructure.models import (
    DocumentNoteLineModel,
    DocumentNoteModel,
    PurchaseInvoiceLineModel,
    PurchaseInvoiceModel,
    SalesInvoiceLineModel,
    SalesInvoiceModel,
)
from app.identity.users.domain.entities import Principal
from app.inventory.contracts import (
    ConversionInput,
    CountInput,
    Entry,
    Location,
    Product,
    ReturnInput,
    TransferInput,
)
from app.inventory.ledger import ledger
from app.inventory.models import (
    Conversion,
    Download,
    InventoryCount,
    Item,
    Movement,
    Transfer,
    TransferLayer,
    Warehouse,
)
from app.inventory.stock_history import apply_movement, transfer_layers
from app.inventory.valuation import Stock
from app.reporting.center.render import ReportDocument, render


def visible(
    row: Item | Warehouse | Movement | Transfer | Conversion | InventoryCount,
) -> dict[str, Any]:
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


def replay[T: Item | Warehouse | Movement | Transfer | Conversion | InventoryCount](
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


def stock_before_move(
    u: Work, c: UUID, item: Item, warehouse: UUID, day: date, before_sequence: int | None = None
) -> tuple[Stock, int]:
    history = list(
        u.session.scalars(
            select(Movement)
            .where(
                Movement.company_id == c,
                Movement.item_id == item.id,
                Movement.warehouse_id == warehouse,
            )
            .order_by(Movement.sequence)
        )
    )
    if before_sequence is not None:
        history = [move for move in history if move.sequence < before_sequence]
    stock = Stock(item.method)
    for move in history:
        if move.occurred_on > day:
            raise AccountingError(
                "INVENTORY_BACKDATED", "후속 수불보다 앞선 날짜에 등록할 수 없습니다.", 409
            )
        if move.transfer_id:
            apply_movement(stock, move, transfer_layers(u.session, c, move.transfer_id))
            continue
        journal = u.journals.get(c, move.journal_id) if move.journal_id else None
        if (
            not journal
            or not move.source_id
            or u.assets.is_reversed(c, move.source_id)
            or u.assets.is_reversed(c, journal.id)
        ):
            raise StateConflict()
        if journal.status == "REJECTED":
            continue
        if journal.status != "POSTED":
            raise AccountingError("INVENTORY_PENDING", "이전 수불 전표의 승인을 완료하세요.", 409)
        apply_movement(stock, move, [])
    return stock, len(history)


def open_inventory_day(u: Work, c: UUID, day: date) -> UUID:
    period = next((p for p in u.periods.list(c) if p.start_date <= day <= p.end_date), None)
    if period is None:
        raise AccountingError("PERIOD_NOT_OPEN", "이동일에 열린 회계기간이 없습니다.", 409)
    u.lock_period(c, period.id)
    current = u.periods.get(company_id=c, resource_id=period.id)
    if current is None or current.status != "OPEN":
        raise AccountingError("PERIOD_NOT_OPEN", "이동일에 열린 회계기간이 없습니다.", 409)
    u.dimensions.lock_scope(c)
    return period.id


def exact_inventory_decimal(amount: Decimal) -> Decimal:
    try:
        return require_money(amount).quantize(MONEY_QUANTUM)
    except ValueError as error:
        raise AccountingError(
            "INVENTORY_PRECISION", "환산·이동 원가를 정확히 저장할 수 없습니다.", 409
        ) from error


def transfer_snapshot(
    u: Work,
    c: UUID,
    item: Item,
    source: UUID,
    destination: UUID,
    day: date,
) -> tuple[Stock, int, int, str]:
    left, left_seq = stock_before_move(u, c, item, source, day)
    right, right_seq = stock_before_move(u, c, item, destination, day)
    state = value_digest(
        (left_seq, left.layers, left.origins, right_seq, right.layers, right.origins)
    )
    return left, left_seq, right_seq, state


def inventory_draft(
    u: Work,
    c: UUID,
    period: UUID,
    day: date,
    author: UUID,
    description: str,
    debit: UUID,
    credit: UUID,
    amount: Decimal,
    evidence: tuple[UUID, ...],
) -> UUID:
    now = u.now()
    draft = Journal(
        id=uuid4(),
        company_id=c,
        accounting_period_id=period,
        entry_date=day,
        description=description,
        source_type="INVENTORY",
        proposal_origin="DETERMINISTIC",
        status="DRAFT",
        version=1,
        created_by=author,
        created_at=now,
        updated_at=now,
        evidence_ids=evidence,
        lines=(
            JournalLine(
                id=uuid4(),
                line_no=1,
                account_id=debit,
                debit_amount=amount,
                credit_amount=Decimal(0),
            ),
            JournalLine(
                id=uuid4(),
                line_no=2,
                account_id=credit,
                debit_amount=Decimal(0),
                credit_amount=amount,
            ),
        ),
    )
    validate_journal(u, draft)
    u.journals.add(draft)
    u.session.flush()
    return draft.id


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

    def transfers(self, actor: Principal, c: UUID) -> list[dict[str, Any]]:
        with self.factory() as u:
            require_read(u, actor, c)
            return [
                self._transfer(u, row)
                for row in u.session.scalars(
                    select(Transfer)
                    .where(Transfer.company_id == c)
                    .order_by(Transfer.occurred_on.desc(), Transfer.id)
                )
            ]

    @staticmethod
    def _transfer(u: Work, row: Transfer) -> dict[str, Any]:
        state = visible(row)
        state.pop("approval_key")
        state["status"] = "APPROVED" if row.approved_at else "REVIEW_REQUIRED"
        layers = transfer_layers(u.session, row.company_id, row.id)
        state["amount"] = sum((layer.amount for layer in layers), Decimal(0)) if layers else None
        state["layers"] = [
            dict(quantity=v.quantity, amount=v.amount, origin_id=v.origin_id) for v in layers
        ]
        return state

    def register_conversion(
        self,
        actor: Principal,
        c: UUID,
        key: str,
        data: ConversionInput,
    ) -> dict[str, Any]:
        with self.factory() as u:
            require_company(u, actor, c, "inventory.uom.approve")
            u.dimensions.lock_scope(c)
            fp = value_digest(data.model_dump())
            old = replay(u, Conversion, c, actor.user_id, key, fp)
            if old:
                return visible(old)
            item = u.session.scalar(
                select(Item).where(Item.company_id == c, Item.id == data.item_id)
            )
            if not item:
                raise ResourceNotFound()
            if data.from_unit == item.unit or (
                data.effective_to and data.effective_to < data.effective_from
            ):
                raise AccountingError(
                    "INVENTORY_UOM_INVALID", "기준 단위와 환산효력 기간을 확인하세요."
                )
            overlapping = u.session.scalar(
                select(Conversion.id)
                .where(
                    Conversion.company_id == c,
                    Conversion.item_id == item.id,
                    Conversion.from_unit == data.from_unit,
                    Conversion.effective_from <= (data.effective_to or date.max),
                    (Conversion.effective_to.is_(None))
                    | (Conversion.effective_to >= data.effective_from),
                )
                .limit(1)
            )
            if overlapping:
                raise StateConflict()
            row = Conversion(
                id=uuid4(),
                company_id=c,
                created_by=actor.user_id,
                created_at=u.now(),
                request_key=key,
                fingerprint=fp,
                to_unit=item.unit,
                **data.model_dump(exclude={"factor"}),
                factor=exact_inventory_decimal(data.factor),
            )
            u.session.add(row)
            return visible(row)

    def request_transfer(
        self,
        actor: Principal,
        c: UUID,
        key: str,
        data: TransferInput,
    ) -> dict[str, Any]:
        with self.factory() as u:
            require_company(u, actor, c, "inventory.manage")
            fp = value_digest(data.model_dump())
            old = replay(u, Transfer, c, actor.user_id, key, fp)
            if old:
                return self._transfer(u, old)
            if data.from_warehouse_id == data.to_warehouse_id:
                raise AccountingError("INVENTORY_SAME_WAREHOUSE", "다른 도착 창고를 선택하세요.")
            item = u.session.scalar(
                select(Item).where(Item.company_id == c, Item.id == data.item_id)
            )
            warehouses = set(
                u.session.scalars(
                    select(Warehouse.id).where(
                        Warehouse.company_id == c,
                        Warehouse.id.in_((data.from_warehouse_id, data.to_warehouse_id)),
                    )
                )
            )
            if not item or len(warehouses) != 2:
                raise ResourceNotFound()
            if data.evidence_id:
                require_company(u, actor, c, "evidence.read")
                if not u.reference_exists(c, "evidence", data.evidence_id):
                    raise ResourceNotFound()
            open_inventory_day(u, c, data.occurred_on)
            conversion = None
            quantity = exact_inventory_decimal(data.input_quantity)
            if data.input_unit != item.unit:
                conversion = u.session.scalar(
                    select(Conversion).where(
                        Conversion.company_id == c,
                        Conversion.item_id == item.id,
                        Conversion.from_unit == data.input_unit,
                        Conversion.effective_from <= data.occurred_on,
                        (Conversion.effective_to.is_(None))
                        | (Conversion.effective_to >= data.occurred_on),
                    )
                )
                if not conversion:
                    raise AccountingError(
                        "INVENTORY_UOM_UNVERIFIED", "이동일에 승인된 단위 환산이 없습니다.", 409
                    )
                with localcontext() as context:
                    context.prec = 48
                    quantity = exact_inventory_decimal(quantity * conversion.factor)
            stock, _, _, source = transfer_snapshot(
                u,
                c,
                item,
                data.from_warehouse_id,
                data.to_warehouse_id,
                data.occurred_on,
            )
            stock.take(quantity)
            row = Transfer(
                id=uuid4(),
                company_id=c,
                created_by=actor.user_id,
                created_at=u.now(),
                request_key=key,
                fingerprint=fp,
                quantity=quantity,
                version=1,
                stock_digest=source,
                conversion_id=conversion.id if conversion else None,
                **data.model_dump(exclude={"input_quantity"}),
                input_quantity=exact_inventory_decimal(data.input_quantity),
            )
            u.session.add(row)
            return self._transfer(u, row)

    def approve_transfer(
        self,
        actor: Principal,
        c: UUID,
        resource: UUID,
        expected_version: int,
        key: str,
    ) -> dict[str, Any]:
        with self.factory() as u:
            require_company(u, actor, c, "inventory.transfer.approve")
            row = u.session.scalar(
                select(Transfer).where(Transfer.company_id == c, Transfer.id == resource)
            )
            if not row:
                raise ResourceNotFound()
            if row.approved_by == actor.user_id and row.approval_key == key:
                return self._transfer(u, row)
            if row.version != expected_version:
                raise VersionConflict()
            if row.created_by == actor.user_id:
                raise AuthorizationDenied()
            if u.session.scalar(
                select(Transfer.id).where(
                    Transfer.company_id == c,
                    Transfer.approved_by == actor.user_id,
                    Transfer.approval_key == key,
                )
            ):
                raise StateConflict()
            open_inventory_day(u, c, row.occurred_on)
            # 같은 사건을 동시에 승인한 경우 회사·기간 잠금 이후의 버전으로 다시 확인한다.
            u.session.refresh(row)
            if row.approved_by == actor.user_id and row.approval_key == key:
                return self._transfer(u, row)
            if row.version != expected_version or row.approved_by is not None:
                raise VersionConflict()
            item = u.session.scalar(
                select(Item).where(Item.company_id == c, Item.id == row.item_id)
            )
            assert item is not None
            stock, left, right, digest = transfer_snapshot(
                u,
                c,
                item,
                row.from_warehouse_id,
                row.to_warehouse_id,
                row.occurred_on,
            )
            if digest != row.stock_digest:
                raise AccountingError(
                    "INVENTORY_TRANSFER_STALE", "창고 수불이 변경되어 새로 요청해야 합니다.", 409
                )
            parts = [
                (q, exact_inventory_decimal(a), origin) for q, a, origin in stock.take(row.quantity)
            ]
            amount = exact_inventory_decimal(sum((a for _, a, _ in parts), Decimal(0)))
            now = u.now()
            for kind, warehouse, sequence in (
                ("TRANSFER_OUT", row.from_warehouse_id, left),
                ("TRANSFER_IN", row.to_warehouse_id, right),
            ):
                u.session.add(
                    Movement(
                        id=uuid4(),
                        company_id=c,
                        created_by=row.created_by,
                        created_at=now,
                        request_key=f"transfer:{row.id}:{kind}",
                        fingerprint=row.fingerprint,
                        item_id=item.id,
                        warehouse_id=warehouse,
                        occurred_on=row.occurred_on,
                        sequence=sequence + 1,
                        kind=kind,
                        quantity=row.quantity,
                        amount=amount,
                        transfer_id=row.id,
                        journal_id=None,
                        source_id=None,
                    )
                )
            for index, (quantity, value, origin) in enumerate(parts, start=1):
                u.session.add(
                    TransferLayer(
                        id=uuid4(),
                        company_id=c,
                        transfer_id=row.id,
                        origin_id=origin,
                        position=index,
                        quantity=quantity,
                        amount=value,
                    )
                )
            row.approved_by, row.approved_at, row.approval_key, row.version = (
                actor.user_id,
                now,
                key,
                2,
            )
            u.session.flush()
            return self._transfer(u, row)

    def counts(self, actor: Principal, c: UUID) -> list[dict[str, Any]]:
        with self.factory() as u:
            require_read(u, actor, c)
            return [
                self._count(u, row)
                for row in u.session.scalars(
                    select(InventoryCount)
                    .where(InventoryCount.company_id == c)
                    .order_by(InventoryCount.occurred_on.desc(), InventoryCount.id)
                )
            ]

    @staticmethod
    def _count(u: Work, row: InventoryCount) -> dict[str, Any]:
        result = visible(row)
        result.pop("review_key")
        journal = u.journals.get(row.company_id, row.journal_id) if row.journal_id else None
        result["status"] = (
            journal.status
            if journal
            else "COMPLETED"
            if row.reviewed_by
            else "COST_BASIS_REQUIRED"
            if row.counted_quantity > row.book_quantity
            else "REVIEW_REQUIRED"
        )
        result["variance"] = row.counted_quantity - row.book_quantity
        return result

    def request_count(
        self, actor: Principal, c: UUID, key: str, data: CountInput
    ) -> dict[str, Any]:
        with self.factory() as u:
            for permission in ("inventory.count", "evidence.read", "journal.propose"):
                require_company(u, actor, c, permission)
            fp = value_digest(data.model_dump())
            old = replay(u, InventoryCount, c, actor.user_id, key, fp)
            if old:
                return self._count(u, old)
            item = u.session.scalar(
                select(Item).where(Item.company_id == c, Item.id == data.item_id)
            )
            warehouse = u.session.scalar(
                select(Warehouse.id).where(
                    Warehouse.company_id == c, Warehouse.id == data.warehouse_id
                )
            )
            if not item or not warehouse or not u.reference_exists(c, "evidence", data.evidence_id):
                raise ResourceNotFound()
            open_inventory_day(u, c, data.occurred_on)
            stock, sequence = stock_before_move(u, c, item, warehouse, data.occurred_on)
            if data.kind != "COUNT" and data.counted_quantity >= stock.quantity:
                raise AccountingError(
                    "INVENTORY_LOSS_REQUIRED", "폐기·감모는 장부보다 적은 실재고를 입력하세요."
                )
            row = InventoryCount(
                id=uuid4(),
                company_id=c,
                created_by=actor.user_id,
                created_at=u.now(),
                request_key=key,
                fingerprint=fp,
                version=1,
                book_quantity=stock.quantity,
                book_amount=stock.amount,
                stock_digest=value_digest((sequence, stock.layers, stock.origins)),
                **data.model_dump(exclude={"counted_quantity"}),
                counted_quantity=exact_inventory_decimal(data.counted_quantity),
            )
            u.session.add(row)
            return self._count(u, row)

    def review_count(
        self,
        actor: Principal,
        c: UUID,
        resource: UUID,
        version: int,
        expense: UUID | None,
        key: str,
    ) -> dict[str, Any]:
        with self.factory() as u:
            require_company(u, actor, c, "inventory.adjust")
            row = u.session.scalar(
                select(InventoryCount).where(
                    InventoryCount.company_id == c, InventoryCount.id == resource
                )
            )
            if not row:
                raise ResourceNotFound()
            if row.reviewed_by == actor.user_id and row.review_key == key:
                old_journal = u.journals.get(c, row.journal_id) if row.journal_id else None
                if (old_journal.lines[0].account_id if old_journal else None) != expense:
                    raise StateConflict()
                return self._count(u, row)
            if row.version != version:
                raise VersionConflict()
            if row.created_by == actor.user_id:
                raise AuthorizationDenied()
            if u.session.scalar(
                select(InventoryCount.id).where(
                    InventoryCount.company_id == c,
                    InventoryCount.reviewed_by == actor.user_id,
                    InventoryCount.review_key == key,
                )
            ):
                raise StateConflict()
            period_id = open_inventory_day(u, c, row.occurred_on)
            # 차이가 없는 실사도 같은 검토를 두 번 기록할 수 없다.
            u.session.refresh(row)
            if row.reviewed_by is not None:
                if row.reviewed_by == actor.user_id and row.review_key == key:
                    old_journal = u.journals.get(c, row.journal_id) if row.journal_id else None
                    if (old_journal.lines[0].account_id if old_journal else None) == expense:
                        return self._count(u, row)
                raise VersionConflict()
            if row.version != version:
                raise VersionConflict()
            item = u.session.scalar(
                select(Item).where(Item.company_id == c, Item.id == row.item_id)
            )
            assert item is not None
            stock, sequence = stock_before_move(u, c, item, row.warehouse_id, row.occurred_on)
            if value_digest((sequence, stock.layers, stock.origins)) != row.stock_digest:
                raise AccountingError(
                    "INVENTORY_COUNT_STALE", "실사 이후 수불이 달라졌습니다.", 409
                )
            loss = row.book_quantity - row.counted_quantity
            if loss < 0:
                raise AccountingError(
                    "INVENTORY_COST_BASIS_REQUIRED",
                    "증가분의 취득원가와 승인 정책을 확인하세요.",
                    409,
                )
            if not loss and expense is not None:
                raise StateConflict()
            if loss:
                if expense is None or account_type(u, c, expense) != "EXPENSE":
                    raise AccountingError(
                        "INVENTORY_ACCOUNT_INVALID", "승인할 재고손실 비용 계정을 선택하세요."
                    )
                amount = stock.issue(loss)
                journal = inventory_draft(
                    u,
                    c,
                    period_id,
                    row.occurred_on,
                    row.created_by,
                    f"재고 {row.kind} {item.code}",
                    expense,
                    item.inventory_account_id,
                    amount,
                    (row.evidence_id,),
                )
                row.journal_id = journal
                u.session.add(
                    Movement(
                        id=uuid4(),
                        company_id=c,
                        created_by=row.created_by,
                        created_at=u.now(),
                        request_key=f"count:{row.id}",
                        fingerprint=row.fingerprint,
                        item_id=item.id,
                        warehouse_id=row.warehouse_id,
                        occurred_on=row.occurred_on,
                        sequence=sequence + 1,
                        kind="COUNT_LOSS" if row.kind == "COUNT" else row.kind,
                        quantity=loss,
                        amount=amount,
                        journal_id=journal,
                        source_id=journal,
                        count_id=row.id,
                    )
                )
            row.reviewed_by, row.review_key, row.version = actor.user_id, key, 2
            u.session.flush()
            return self._count(u, row)

    def return_stock(
        self, actor: Principal, c: UUID, key: str, data: ReturnInput
    ) -> dict[str, Any]:
        with self.factory() as u:
            for permission in (
                "inventory.manage",
                "journal.propose",
                "invoice.read",
                "evidence.read",
            ):
                require_company(u, actor, c, permission)
            fp = value_digest(data.model_dump())
            old = replay(u, Movement, c, actor.user_id, key, fp)
            if old:
                return visible(old)
            original = u.session.scalar(
                select(Movement).where(
                    Movement.company_id == c, Movement.id == data.original_move_id
                )
            )
            note = u.session.scalar(
                select(DocumentNoteModel).where(
                    DocumentNoteModel.company_id == c, DocumentNoteModel.id == data.note_id
                )
            )
            if not original or not note:
                raise ResourceNotFound()
            if note.version != data.expected_version:
                raise VersionConflict()
            purchase = original.kind == "RECEIPT"
            invalid = AccountingError(
                "INVENTORY_RETURN_SOURCE",
                "원입고·출고와 기표된 정정 전표의 일치를 확인하세요.",
                409,
            )
            if (
                original.kind not in ("RECEIPT", "ISSUE")
                or note.note_type != "CREDIT_NOTE"
                or note.status != "APPLIED"
            ):
                raise invalid
            invoice_model = PurchaseInvoiceModel if purchase else SalesInvoiceModel
            invoice_id = note.purchase_invoice_id if purchase else note.sales_invoice_id
            invoice = u.session.scalar(
                select(invoice_model).where(
                    invoice_model.company_id == c, invoice_model.id == invoice_id
                )
            )
            posted = u.journals.get(c, data.source_id)
            origin = u.journals.get(c, original.source_id) if original.source_id else None
            expense = u.journals.get(c, original.journal_id) if original.journal_id else None
            if (
                not invoice
                or not invoice.transaction_id
                or not origin
                or not expense
                or origin.source_transaction_id != invoice.transaction_id
                or expense.status != "POSTED"
                or not note.evidence_id
                or not note.transaction_id
                or not posted
                or posted.status != "POSTED"
                or posted.source_transaction_id != note.transaction_id
                or posted.entry_date != note.accounting_date
                or posted.entry_date < original.occurred_on
                or u.assets.is_reversed(c, posted.id)
            ):
                raise invalid
            lines = list(
                u.session.scalars(
                    select(DocumentNoteLineModel).where(
                        DocumentNoteLineModel.company_id == c,
                        DocumentNoteLineModel.invoice_id == note.id,
                    )
                )
            )
            invoice_line = PurchaseInvoiceLineModel if purchase else SalesInvoiceLineModel
            invoice_quantities = list(
                u.session.scalars(
                    select(invoice_line.quantity).where(
                        invoice_line.company_id == c, invoice_line.invoice_id == invoice.id
                    )
                )
            )
            if (
                len(lines) != 1
                or lines[0].quantity != original.quantity
                or invoice_quantities != [original.quantity]
            ):
                raise AccountingError(
                    "INVENTORY_RETURN_QUANTITY",
                    "원수불 전량과 일치하는 단일 품목 반품만 지원합니다.",
                    409,
                )
            if u.session.scalar(
                select(Movement.id)
                .where(
                    Movement.company_id == c,
                    (Movement.original_move_id == original.id)
                    | (Movement.note_id == note.id)
                    | (Movement.source_id == posted.id),
                )
                .limit(1)
            ):
                raise StateConflict()
            period_id = open_inventory_day(u, c, posted.entry_date)
            item = u.session.scalar(
                select(Item).where(Item.company_id == c, Item.id == original.item_id)
            )
            assert item is not None
            stock, seq = stock_before_move(u, c, item, original.warehouse_id, posted.entry_date)
            asset_lines = [
                line for line in posted.lines if line.account_id == item.inventory_account_id
            ]
            journal = posted.id
            if purchase:
                parts = stock.take(original.quantity)
                if item.method == "FIFO" and any(origin != original.id for _, _, origin in parts):
                    raise AccountingError(
                        "INVENTORY_RETURN_COST",
                        "원입고의 FIFO 원가층을 전량 확인할 수 없습니다.",
                        409,
                    )
                cost = sum((amount for _, amount, _ in parts), Decimal(0))
                if (
                    cost != original.amount
                    or len(asset_lines) != 1
                    or asset_lines[0].credit_amount != cost
                    or asset_lines[0].debit_amount
                ):
                    raise AccountingError(
                        "INVENTORY_RETURN_COST",
                        "현재 출고 원가와 원입고·반품 전표의 원가가 다릅니다.",
                        409,
                    )
            else:
                if asset_lines or any(
                    line.account_id == item.cost_account_id for line in posted.lines
                ):
                    raise invalid
                prior, _ = stock_before_move(
                    u, c, item, original.warehouse_id, original.occurred_on, original.sequence
                )
                layers = prior.take(original.quantity)
                if len(layers) != 1 or layers[0][1] != original.amount:
                    raise AccountingError(
                        "INVENTORY_RETURN_COST",
                        "여러 출고 원가층의 복합 반품은 별도 검토가 필요합니다.",
                        409,
                    )
                journal = inventory_draft(
                    u,
                    c,
                    period_id,
                    posted.entry_date,
                    actor.user_id,
                    f"매출반품 원가 {item.code}",
                    item.inventory_account_id,
                    item.cost_account_id,
                    original.amount,
                    (note.evidence_id,),
                )
            row = Movement(
                id=uuid4(),
                company_id=c,
                created_by=actor.user_id,
                created_at=u.now(),
                request_key=key,
                fingerprint=fp,
                item_id=item.id,
                warehouse_id=original.warehouse_id,
                occurred_on=posted.entry_date,
                sequence=seq + 1,
                kind="PURCHASE_RETURN" if purchase else "SALES_RETURN",
                quantity=original.quantity,
                amount=original.amount,
                source_id=posted.id,
                journal_id=journal,
                original_move_id=original.id,
                note_id=note.id,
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
            stock, sequence = stock_before_move(u, c, item, data.warehouse_id, source.entry_date)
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
                sequence=sequence + 1,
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
                ("transfers", "창고 이동"),
                ("counts", "실사"),
            ):
                for index, row in enumerate(report.get(name, ()), 1):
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
