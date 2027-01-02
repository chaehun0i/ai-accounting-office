"""기표 상태를 재조회해 수불과 원장을 대사한다. 세무 금액은 산출하지 않는다."""

from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.accounting.journals.domain.errors import AccountingError
from app.accounting.journals.infrastructure.models import JournalEvidenceModel, JournalModel
from app.assets.infrastructure.repository import AssetRepository
from app.core.digests import value_digest
from app.inventory.models import InventoryCount, Item, Movement, Transfer, TransferLayer, Warehouse
from app.inventory.stock_history import INCOMING, apply_movement
from app.inventory.valuation import Stock


def ledger(session: Session, company: UUID, start: date, end: date) -> dict[str, Any]:
    assets = AssetRepository(session)
    rows = []
    stocks: dict[tuple[UUID, UUID], Stock] = {}
    uncertain: set[tuple[UUID, UUID]] = set()
    layers: list[dict[str, Any]] = []
    groups: dict[tuple[UUID, UUID], dict[str, Any]] = {}
    issues = set()
    accounts: dict[UUID, Decimal] = defaultdict(Decimal)
    statement = (
        select(Movement, Item, Warehouse)
        .join(Item, Item.id == Movement.item_id)
        .join(Warehouse, Warehouse.id == Movement.warehouse_id)
        .where(
            Movement.company_id == company,
            Item.company_id == company,
            Warehouse.company_id == company,
            Movement.occurred_on <= end,
        )
        .order_by(Movement.occurred_on, Movement.item_id, Movement.warehouse_id, Movement.sequence)
    )
    movements = session.execute(statement).all()
    transfers = {
        row.id: row
        for row in session.scalars(
            select(Transfer)
            .where(Transfer.company_id == company, Transfer.occurred_on <= end)
            .order_by(Transfer.occurred_on, Transfer.id)
        )
    }
    counts = {
        row.id: row
        for row in session.scalars(
            select(InventoryCount)
            .where(InventoryCount.company_id == company, InventoryCount.occurred_on <= end)
            .order_by(InventoryCount.occurred_on, InventoryCount.id)
        )
    }
    if any(row.reviewed_by is None for row in counts.values()):
        issues.add("INVENTORY_COUNT_PENDING")
    parts: dict[UUID, list[TransferLayer]] = defaultdict(list)
    if transfers:
        for part in session.scalars(
            select(TransferLayer)
            .where(TransferLayer.company_id == company, TransferLayer.transfer_id.in_(transfers))
            .order_by(TransferLayer.transfer_id, TransferLayer.position)
        ):
            parts[part.transfer_id].append(part)
    if any(row.approved_at is None for row in transfers.values()):
        issues.add("INVENTORY_TRANSFER_PENDING")
    # 기간 전 수불도 기초 잔액의 근거다. 원전표·역분개·증빙을 수불 건마다 다시 조회하지 않는다.
    filters = (Movement.company_id == company, Movement.occurred_on <= end)
    ids = (
        select(Movement.source_id)
        .where(*filters)
        .union(select(Movement.journal_id).where(*filters))
    )
    journals = (
        {
            j.id: j
            for j in session.scalars(
                select(JournalModel).where(
                    JournalModel.company_id == company, JournalModel.id.in_(ids)
                )
            )
        }
        if movements
        else {}
    )
    reversed_ids = (
        set(
            session.scalars(
                select(JournalModel.reversal_of_id).where(
                    JournalModel.company_id == company,
                    JournalModel.reversal_of_id.in_(ids),
                    JournalModel.entry_date <= end,
                    JournalModel.status == "POSTED",
                )
            )
        )
        if movements
        else set()
    )
    evidence: dict[UUID, list[UUID]] = defaultdict(list)
    if movements:
        for entry, ref in session.execute(
            select(JournalEvidenceModel.journal_entry_id, JournalEvidenceModel.evidence_id)
            .where(
                JournalEvidenceModel.company_id == company,
                JournalEvidenceModel.journal_entry_id.in_(ids),
            )
            .order_by(JournalEvidenceModel.evidence_id)
        ):
            evidence[entry].append(ref)
    for move, item, warehouse in movements:
        key = (item.id, warehouse.id)
        if key not in groups:
            stocks[key] = Stock(item.method)
            groups[key] = dict(
                name=item.name,
                item=item.code,
                warehouse=warehouse.code,
                unit=item.unit,
                method=item.method,
                account=item.inventory_account_id,
                opening=Decimal(0),
                opening_amount=Decimal(0),
                received=Decimal(0),
                received_amount=Decimal(0),
                issued=Decimal(0),
                issued_amount=Decimal(0),
            )
        group = groups[key]
        journal = journals.get(move.journal_id) if move.journal_id else None
        source = journals.get(move.source_id) if move.source_id else None
        transfer = transfers.get(move.transfer_id) if move.transfer_id else None
        status = journal.status if journal and source else "MISSING"
        if move.source_id in reversed_ids or move.journal_id in reversed_ids:
            status = "REVERSED"
        if transfer and transfer.approved_at:
            status = "APPROVED"
        if status not in ("POSTED", "APPROVED"):
            issues.add("INVENTORY_" + status)
        if move.occurred_on >= start or status not in ("POSTED", "APPROVED"):
            rows.append(
                dict(
                    id=move.id,
                    day=move.occurred_on,
                    item=item.code,
                    warehouse=warehouse.code,
                    kind=move.kind,
                    quantity=move.quantity,
                    amount=move.amount,
                    status=status,
                    source=move.source_id,
                    journal=move.journal_id,
                    transaction=source.source_transaction_id if source else None,
                    evidence=(
                        [transfer.evidence_id]
                        if transfer and transfer.evidence_id
                        else evidence[move.source_id]
                        if move.source_id
                        else []
                    ),
                    **({"count_id": move.count_id} if move.count_id else {}),
                    **(
                        {"note_id": move.note_id, "original_move_id": move.original_move_id}
                        if move.note_id
                        else {}
                    ),
                    **({"transfer_id": transfer.id, "reason": transfer.reason} if transfer else {}),
                    version=journal.version if journal else None,
                    actor=move.created_by,
                    created=move.created_at,
                )
            )
        # 미기표 출고는 예약만 유지하며 장부 수량에서는 차감하지 않는다.
        if status != "APPROVED" and (
            not journal or journal.status != "POSTED" or move.journal_id in reversed_ids
        ):
            continue
        # 반올림으로 단가를 만들지 않고 원가층의 금액과 수량을 함께 보존한다.
        stock = stocks[key]
        if key not in uncertain:
            try:
                apply_movement(stock, move, parts[transfer.id] if transfer else [])
            except AccountingError:
                uncertain.add(key)
            if key in uncertain:
                issues.add("INVENTORY_COST_LAYER_INSUFFICIENT")
        sign = 1 if move.kind in INCOMING else -1
        accounts[item.inventory_account_id] += sign * move.amount
        field = "received" if sign == 1 else "issued"
        if move.occurred_on < start:
            field = "opening"
        else:
            sign = 1
        group[field] += sign * move.quantity
        group[field + "_amount"] += sign * move.amount
    for key, g in groups.items():
        if key not in uncertain:
            for number, (units, value) in enumerate(stocks[key].layers, 1):
                layers.append(
                    dict(
                        item=g["item"],
                        warehouse=g["warehouse"],
                        method=g["method"],
                        layer=number,
                        quantity=units,
                        amount=value,
                    )
                )
        for suffix in ("", "_amount"):
            g["closing" + suffix] = (
                g["opening" + suffix] + g["received" + suffix] - g["issued" + suffix]
            )
        accounts.setdefault(g["account"], Decimal(0))
    # 계정에 직접 기표된 누락 입고도 대사 차이로 보여 준다.
    for mapped in session.scalars(
        select(Item.inventory_account_id)
        .where(Item.company_id == company)
        .distinct()
        .order_by(Item.inventory_account_id)
    ):
        accounts.setdefault(mapped, Decimal(0))
    balances = assets.balances(company, end) if accounts else {}
    checks = []
    for account, amount in accounts.items():
        gl = balances.get(account, Decimal(0))
        checks.append(dict(account=account, amount=amount, gl=gl, difference=amount - gl))
        if gl != amount:
            issues.add("INVENTORY_GL_MISMATCH")
    data = dict(
        company=company,
        start=start,
        end=end,
        rows=rows,
        layers=layers,
        balances=list(groups.values()),
        checks=checks,
        issues=sorted(issues),
    )
    if transfers:
        data["transfers"] = [
            dict(
                id=row.id,
                item_id=row.item_id,
                from_warehouse_id=row.from_warehouse_id,
                to_warehouse_id=row.to_warehouse_id,
                day=row.occurred_on,
                quantity=row.quantity,
                input_quantity=row.input_quantity,
                input_unit=row.input_unit,
                conversion_id=row.conversion_id,
                approved_by=row.approved_by,
                approved_at=row.approved_at,
                reason=row.reason,
                evidence_id=row.evidence_id,
                status="APPROVED" if row.approved_at else "REVIEW_REQUIRED",
                layers=[
                    dict(quantity=p.quantity, amount=p.amount, origin_id=p.origin_id)
                    for p in parts[row.id]
                ],
            )
            for row in transfers.values()
        ]
    if counts:
        data["counts"] = [
            dict(
                id=row.id,
                day=row.occurred_on,
                item_id=row.item_id,
                warehouse_id=row.warehouse_id,
                kind=row.kind,
                book_quantity=row.book_quantity,
                book_amount=row.book_amount,
                counted_quantity=row.counted_quantity,
                variance=row.counted_quantity - row.book_quantity,
                reason=row.reason,
                evidence_id=row.evidence_id,
                journal_id=row.journal_id,
                reviewed_by=row.reviewed_by,
                status=journals[row.journal_id].status
                if row.journal_id in journals
                else "COMPLETED"
                if row.reviewed_by
                else "COST_BASIS_REQUIRED"
                if row.counted_quantity > row.book_quantity
                else "REVIEW_REQUIRED",
            )
            for row in counts.values()
        ]
    return {**data, "digest": value_digest(data)}
