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
from app.inventory.models import Item, Movement, Warehouse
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
        journal = journals.get(move.journal_id)
        source = journals.get(move.source_id)
        status = journal.status if journal and source else "MISSING"
        if move.source_id in reversed_ids or move.journal_id in reversed_ids:
            status = "REVERSED"
        if status != "POSTED":
            issues.add("INVENTORY_" + status)
        if move.occurred_on >= start or status != "POSTED":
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
                    evidence=evidence[move.source_id],
                    version=journal.version if journal else None,
                    actor=move.created_by,
                    created=move.created_at,
                )
            )
        # 미기표 출고는 예약만 유지하며 장부 수량에서는 차감하지 않는다.
        if not journal or journal.status != "POSTED" or move.journal_id in reversed_ids:
            continue
        # 반올림으로 단가를 만들지 않고 원가층의 금액과 수량을 함께 보존한다.
        stock = stocks[key]
        if key not in uncertain:
            try:
                if move.kind == "RECEIPT":
                    stock.receive(move.quantity, move.amount)
                elif stock.issue(move.quantity) != move.amount:
                    uncertain.add(key)
            except AccountingError:
                uncertain.add(key)
            if key in uncertain:
                issues.add("INVENTORY_COST_LAYER_INSUFFICIENT")
        sign = 1 if move.kind == "RECEIPT" else -1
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
    return {**data, "digest": value_digest(data)}
