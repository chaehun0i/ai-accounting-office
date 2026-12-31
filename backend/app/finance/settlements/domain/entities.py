"""수금·지급은 원천 전표와 분리된 업무 사건입니다."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID


@dataclass(frozen=True, kw_only=True)
class Allocation:
    target_id: UUID
    allocated_amount: Decimal
    expected_version: int


@dataclass(frozen=True, kw_only=True)
class Settlement:
    id: UUID
    company_id: UUID
    journal_entry_id: UUID
    settlement_date: date
    total_amount: Decimal
    currency_code: str
    method: str
    reference_no: str
    status: str
    version: int
    unapplied_amount: Decimal
    allocations: tuple[Allocation, ...]
    reversal_id: UUID | None = None
    reversal_status: str | None = None
    reversal_date: date | None = None
    applications: tuple[Application, ...] = ()


@dataclass(frozen=True, kw_only=True)
class AppliedAllocation:
    target_id: UUID
    allocated_amount: Decimal


@dataclass(frozen=True, kw_only=True)
class Application:
    id: UUID
    journal_id: UUID
    effective_date: date
    reason: str
    lines: tuple[AppliedAllocation, ...]


@dataclass(frozen=True, kw_only=True)
class SettlementPosition:
    id: UUID
    journal_id: UUID
    settlement_date: date
    status: str
    net_allocated: Decimal
    available_to_apply: Decimal
    reversal_id: UUID | None
    reversal_status: str | None
    reversal_date: date | None
    applications: tuple[Application, ...]
