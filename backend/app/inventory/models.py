"""회사 복합 외래키와 전표 단위의 중복 처리 방지. 기존 전표가 승인 상태의 정본이다."""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database.base import Base
from app.core.database.mixins import UUIDPrimaryKey


class Recorded(UUIDPrimaryKey):
    company_id: Mapped[UUID] = mapped_column(ForeignKey("companies.id"))
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime]
    request_key: Mapped[str] = mapped_column(String(200))
    fingerprint: Mapped[str] = mapped_column(String(64))


def scoped(column: str, table: str) -> ForeignKeyConstraint:
    return ForeignKeyConstraint(["company_id", column], [table + ".company_id", table + ".id"])


def keys() -> tuple[UniqueConstraint, ...]:
    return (
        UniqueConstraint("company_id", "id"),
        UniqueConstraint("company_id", "created_by", "request_key"),
    )


class Warehouse(Recorded, Base):
    __tablename__ = "warehouses"
    code: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(120))
    __table_args__ = (*keys(), UniqueConstraint("company_id", "code"))


class Item(Recorded, Base):
    __tablename__ = "inventory_items"
    code: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(120))
    unit: Mapped[str] = mapped_column(String(20))
    method: Mapped[str] = mapped_column(String(32))
    inventory_account_id: Mapped[UUID]
    cost_account_id: Mapped[UUID]
    __table_args__ = (
        *keys(),
        UniqueConstraint("company_id", "code"),
        scoped("inventory_account_id", "chart_of_accounts"),
        scoped("cost_account_id", "chart_of_accounts"),
        CheckConstraint("method IN ('FIFO','MOVING_WEIGHTED_AVERAGE')", name="method"),
    )


class Transfer(Recorded, Base):
    __tablename__ = "inventory_transfers"
    item_id: Mapped[UUID]
    from_warehouse_id: Mapped[UUID]
    to_warehouse_id: Mapped[UUID]
    occurred_on: Mapped[date]
    input_quantity: Mapped[Decimal]
    input_unit: Mapped[str] = mapped_column(String(20))
    conversion_id: Mapped[UUID | None]
    quantity: Mapped[Decimal]
    reason: Mapped[str] = mapped_column(String(500))
    evidence_id: Mapped[UUID | None]
    approval_key: Mapped[str | None] = mapped_column(String(100))
    stock_digest: Mapped[str] = mapped_column(String(64))
    approved_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime | None]
    version: Mapped[int]
    __table_args__ = (
        *keys(),
        UniqueConstraint("company_id", "approved_by", "approval_key"),
        scoped("item_id", "inventory_items"),
        scoped("from_warehouse_id", "warehouses"),
        scoped("to_warehouse_id", "warehouses"),
        scoped("conversion_id", "inventory_uom_conversions"),
        scoped("evidence_id", "evidences"),
        CheckConstraint(
            "from_warehouse_id <> to_warehouse_id AND quantity > 0 AND input_quantity > 0",
            name="valid",
        ),
        CheckConstraint(
            "(version=1 AND approved_by IS NULL AND approved_at IS NULL AND approval_key IS "
            "NULL) OR "
            "(version=2 AND approved_by <> created_by AND approved_at IS NOT NULL AND "
            "approved_by IS NOT NULL AND approval_key IS NOT NULL)",
            name="approval",
        ),
    )


class Conversion(Recorded, Base):
    __tablename__ = "inventory_uom_conversions"
    item_id: Mapped[UUID]
    from_unit: Mapped[str] = mapped_column(String(20))
    to_unit: Mapped[str] = mapped_column(String(20))
    factor: Mapped[Decimal]
    effective_from: Mapped[date]
    effective_to: Mapped[date | None]
    __table_args__ = (
        *keys(),
        scoped("item_id", "inventory_items"),
        UniqueConstraint("company_id", "item_id", "from_unit", "effective_from"),
        CheckConstraint("factor > 0 AND from_unit <> to_unit", name="factor"),
        CheckConstraint("effective_to IS NULL OR effective_to >= effective_from", name="dates"),
    )


class InventoryCount(Recorded, Base):
    __tablename__ = "inventory_counts"
    item_id: Mapped[UUID]
    warehouse_id: Mapped[UUID]
    occurred_on: Mapped[date]
    kind: Mapped[str] = mapped_column(String(16))
    book_quantity: Mapped[Decimal]
    book_amount: Mapped[Decimal]
    counted_quantity: Mapped[Decimal]
    stock_digest: Mapped[str] = mapped_column(String(64))
    evidence_id: Mapped[UUID]
    reason: Mapped[str] = mapped_column(String(500))
    version: Mapped[int]
    reviewed_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    review_key: Mapped[str | None] = mapped_column(String(100))
    journal_id: Mapped[UUID | None]
    __table_args__ = (
        *keys(),
        scoped("item_id", "inventory_items"),
        scoped("warehouse_id", "warehouses"),
        scoped("evidence_id", "evidences"),
        scoped("journal_id", "journal_entries"),
        UniqueConstraint("company_id", "reviewed_by", "review_key"),
        CheckConstraint(
            "kind IN ('COUNT','SCRAP','SHRINKAGE') AND counted_quantity >= 0 AND "
            "book_quantity >= 0 AND book_amount >= 0",
            name="quantity",
        ),
        CheckConstraint(
            "(version=1 AND reviewed_by IS NULL AND review_key IS NULL AND journal_id IS NULL) OR "
            "(version=2 AND reviewed_by IS NOT NULL AND reviewed_by <> created_by AND "
            "review_key IS NOT NULL "
            "AND ((book_quantity=counted_quantity AND journal_id IS NULL) OR "
            "(book_quantity>counted_quantity AND journal_id IS NOT NULL)))",
            name="review",
        ),
    )


class Movement(Recorded, Base):
    __tablename__ = "inventory_movements"
    item_id: Mapped[UUID]
    warehouse_id: Mapped[UUID]
    occurred_on: Mapped[date]
    sequence: Mapped[int]
    kind: Mapped[str] = mapped_column(String(16))
    quantity: Mapped[Decimal]
    amount: Mapped[Decimal]
    source_id: Mapped[UUID | None]
    journal_id: Mapped[UUID | None]
    transfer_id: Mapped[UUID | None]
    count_id: Mapped[UUID | None]
    original_move_id: Mapped[UUID | None]
    note_id: Mapped[UUID | None]
    __table_args__ = (
        *keys(),
        scoped("item_id", "inventory_items"),
        scoped("warehouse_id", "warehouses"),
        scoped("transfer_id", "inventory_transfers"),
        scoped("count_id", "inventory_counts"),
        scoped("original_move_id", "inventory_movements"),
        scoped("note_id", "document_notes"),
        UniqueConstraint("company_id", "count_id"),
        UniqueConstraint("company_id", "original_move_id"),
        UniqueConstraint("company_id", "note_id"),
        UniqueConstraint("company_id", "transfer_id", "kind"),
        scoped("source_id", "journal_entries"),
        scoped("journal_id", "journal_entries"),
        UniqueConstraint("company_id", "source_id"),
        UniqueConstraint("company_id", "journal_id"),
        UniqueConstraint("company_id", "item_id", "warehouse_id", "sequence"),
        CheckConstraint("quantity>0 AND amount>0 AND sequence>0", name="positive"),
        CheckConstraint(
            "(transfer_id IS NULL AND count_id IS NULL AND original_move_id IS NULL AND "
            "note_id IS NULL "
            "AND source_id IS NOT NULL AND journal_id IS NOT NULL AND "
            "((kind='RECEIPT' AND journal_id=source_id) OR (kind='ISSUE' AND "
            "journal_id<>source_id))) OR "
            "(transfer_id IS NOT NULL AND count_id IS NULL AND original_move_id IS NULL AND "
            "note_id IS NULL "
            "AND source_id IS NULL AND journal_id IS NULL AND kind IN "
            "('TRANSFER_IN','TRANSFER_OUT')) OR "
            "(count_id IS NOT NULL AND transfer_id IS NULL AND original_move_id IS NULL AND "
            "note_id IS NULL "
            "AND source_id IS NOT NULL AND journal_id IS NOT NULL AND journal_id=source_id "
            "AND kind IN ('COUNT_LOSS','SCRAP','SHRINKAGE')) OR "
            "(original_move_id IS NOT NULL AND note_id IS NOT NULL AND transfer_id IS NULL "
            "AND count_id IS NULL "
            "AND source_id IS NOT NULL AND journal_id IS NOT NULL AND "
            "((kind='PURCHASE_RETURN' AND source_id=journal_id) OR (kind='SALES_RETURN' AND "
            "source_id<>journal_id)))",
            name="kind",
        ),
    )


class TransferLayer(UUIDPrimaryKey, Base):
    __tablename__ = "inventory_transfer_layers"
    company_id: Mapped[UUID] = mapped_column(ForeignKey("companies.id"))
    transfer_id: Mapped[UUID]
    origin_id: Mapped[UUID | None]
    position: Mapped[int]
    quantity: Mapped[Decimal]
    amount: Mapped[Decimal]
    __table_args__ = (
        scoped("transfer_id", "inventory_transfers"),
        scoped("origin_id", "inventory_movements"),
        UniqueConstraint("transfer_id", "position"),
        CheckConstraint("quantity>0 AND amount>0 AND position>0", name="positive"),
    )


class Download(UUIDPrimaryKey, Base):
    __tablename__ = "inventory_downloads"
    company_id: Mapped[UUID] = mapped_column(ForeignKey("companies.id"))
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime]
    as_of: Mapped[date]
    fingerprint: Mapped[str] = mapped_column(String(64))
    file_hash: Mapped[str] = mapped_column(String(64))
    format: Mapped[str] = mapped_column(String(4))
