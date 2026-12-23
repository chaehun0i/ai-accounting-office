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


class Movement(Recorded, Base):
    __tablename__ = "inventory_movements"
    item_id: Mapped[UUID]
    warehouse_id: Mapped[UUID]
    occurred_on: Mapped[date]
    sequence: Mapped[int]
    kind: Mapped[str] = mapped_column(String(12))
    quantity: Mapped[Decimal]
    amount: Mapped[Decimal]
    source_id: Mapped[UUID]
    journal_id: Mapped[UUID]
    __table_args__ = (
        *keys(),
        scoped("item_id", "inventory_items"),
        scoped("warehouse_id", "warehouses"),
        scoped("source_id", "journal_entries"),
        scoped("journal_id", "journal_entries"),
        UniqueConstraint("company_id", "source_id"),
        UniqueConstraint("company_id", "journal_id"),
        UniqueConstraint("company_id", "item_id", "warehouse_id", "sequence"),
        CheckConstraint("quantity>0 AND amount>0 AND sequence>0", name="positive"),
        CheckConstraint(
            "(kind='RECEIPT' AND journal_id=source_id) OR (kind='ISSUE' AND journal_id<>source_id)",
            name="kind",
        ),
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
