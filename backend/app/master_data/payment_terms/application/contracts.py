# 거래처가 참조할 수 있는 결제 조건을 조회하고 저장하는 계약이다.
from typing import Protocol
from uuid import UUID

from app.master_data.payment_terms.domain.entities import PaymentTerm


class PaymentTerms(Protocol):
    def get(self, *, company_id: UUID, resource_id: UUID) -> PaymentTerm | None: ...
    def list(self, company_id: UUID) -> list[PaymentTerm]: ...
    def add(self, value: PaymentTerm) -> None: ...
