# 회계기간의 시작일과 종료일, 마감 상태를 한 단위로 표현한다.
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from uuid import UUID, uuid4


@dataclass(frozen=True, kw_only=True)
class Period:
    id: UUID = field(default_factory=uuid4)
    company_id: UUID
    fiscal_year: int
    period_no: int
    start_date: date
    end_date: date
    status: str = "OPEN"
    close_version: int = 0
    closed_at: datetime | None = None
    closed_by: UUID | None = None
    version: int = 1
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
