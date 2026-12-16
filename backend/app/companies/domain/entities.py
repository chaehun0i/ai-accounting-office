# 회사의 기본 정보와 특정 사용자가 그 회사에서 갖는 구성원 자격을 분리한다.
from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID


@dataclass
class Company:
    id: UUID
    tenant_id: UUID
    company_name: str
    business_number: str
    taxpayer_type: str
    opening_date: date
    address: str
    corporation_number: str | None = None
    status: str = "ACTIVE"
    version: int = 1
    created_at: datetime | None = None
    updated_at: datetime | None = None
    timezone: str = "Asia/Seoul"


@dataclass(frozen=True)
class Membership:
    id: UUID
    user_id: UUID
    email: str
    role_code: str
    status: str
    joined_at: datetime
    revoked_at: datetime | None
    version: int
    user_status: str
    permissions: tuple[str, ...]


@dataclass(frozen=True)
class CompanyAccess:
    company: Company
    role_code: str
    permissions: tuple[str, ...]


@dataclass(frozen=True)
class MembershipChange:
    id: UUID
    company_id: UUID
    user_id: UUID
    actor_id: UUID
    action: str
    before_role: str
    after_role: str | None
    expected_version: int
    permission_digest: str
    command_key: UUID
    request_event_id: UUID | None
    reason: str
    created_at: datetime
