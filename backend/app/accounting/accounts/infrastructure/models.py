# 현재 계정과 변경 이력을 나누어 저장해 설정 변경 전후를 추적한다.
from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database.base import Base
from app.core.database.mixins import Timestamped, UUIDPrimaryKey, Versioned


class AccountModel(UUIDPrimaryKey, Timestamped, Versioned, Base):
    __tablename__ = "chart_of_accounts"
    company_id: Mapped[UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="RESTRICT"), index=True
    )
    template_account_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("coa_template_accounts.id", ondelete="RESTRICT"), index=True
    )
    account_code: Mapped[str] = mapped_column(String(20))
    control_account_type: Mapped[str | None] = mapped_column(String(24))
    account_name: Mapped[str] = mapped_column(String(200))
    account_type: Mapped[str] = mapped_column(String(16))
    normal_balance: Mapped[str] = mapped_column(String(6))
    parent_account_id: Mapped[UUID | None] = mapped_column(index=True)
    posting_allowed: Mapped[bool]
    is_contra: Mapped[bool] = mapped_column(server_default=text("false"))
    status: Mapped[str] = mapped_column(String(16), server_default=text("'ACTIVE'"))
    __table_args__ = (
        CheckConstraint(
            "control_account_type IS NULL OR "
            "(control_account_type IN ('BANK_CASH','CARD_CLEARING') AND account_type = 'ASSET') OR "
            "(control_account_type = 'CARD_PAYABLE' AND account_type = 'LIABILITY')",
            name="control_role",
        ),
        UniqueConstraint("company_id", "id"),
        UniqueConstraint("company_id", "account_code"),
        ForeignKeyConstraint(
            ["company_id", "parent_account_id"],
            ["chart_of_accounts.company_id", "chart_of_accounts.id"],
            ondelete="RESTRICT",
        ),
        Index("ix_chart_of_accounts_parent", "company_id", "parent_account_id"),
        CheckConstraint(
            "parent_account_id IS NULL OR parent_account_id <> id", name="parent_not_self"
        ),
        CheckConstraint(
            "account_type IN ('ASSET','LIABILITY','EQUITY','REVENUE','EXPENSE')", name="type"
        ),
        CheckConstraint("normal_balance IN ('DEBIT','CREDIT')", name="balance_side"),
        CheckConstraint(
            "normal_balance = CASE WHEN (account_type IN ('ASSET','EXPENSE')) "
            "<> is_contra THEN 'DEBIT' ELSE 'CREDIT' END",
            name="normal_balance",
        ),
        CheckConstraint("status IN ('ACTIVE','INACTIVE')", name="status"),
        CheckConstraint("version >= 1", name="version"),
    )


class AccountChangeModel(UUIDPrimaryKey, Base):
    __tablename__ = "account_changes"
    company_id: Mapped[UUID] = mapped_column(ForeignKey("companies.id", ondelete="RESTRICT"))
    account_id: Mapped[UUID] = mapped_column()
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    action: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str | None] = mapped_column(String(500))
    before_code: Mapped[str] = mapped_column(String(20))
    after_code: Mapped[str] = mapped_column(String(20))
    before_name: Mapped[str] = mapped_column(String(200))
    after_name: Mapped[str] = mapped_column(String(200))
    before_status: Mapped[str] = mapped_column(String(16))
    after_status: Mapped[str] = mapped_column(String(16))
    previous_version: Mapped[int]
    next_version: Mapped[int]
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        Index("ix_account_changes_company_account", "company_id", "account_id"),
        ForeignKeyConstraint(
            ["company_id", "account_id"],
            ["chart_of_accounts.company_id", "chart_of_accounts.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("next_version = previous_version + 1", name="version_step"),
        Index("ix_account_changes_company_account", "company_id", "account_id"),
    )
