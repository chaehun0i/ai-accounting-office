"""입고 원가층을 거래 순서대로 소진한다. 기말 잔량은 월별로 초기화하지 않는다."""

from dataclasses import dataclass, field
from decimal import Decimal, localcontext

from app.accounting.journals.domain.errors import AccountingError
from app.core.values import require_money


@dataclass
class Stock:
    method: str
    layers: list[tuple[Decimal, Decimal]] = field(default_factory=list)

    @property
    def quantity(self) -> Decimal:
        return sum((q for q, _ in self.layers), Decimal(0))

    @property
    def amount(self) -> Decimal:
        return sum((a for _, a in self.layers), Decimal(0))

    def receive(self, q: Decimal, a: Decimal) -> None:
        if q <= 0 or a <= 0 or self.method not in ("FIFO", "MOVING_WEIGHTED_AVERAGE"):
            raise AccountingError("INVENTORY_COST_INVALID", "수량·취득원가·평가법을 확인하세요.")
        if self.method == "FIFO":
            self.layers.append((q, a))
        else:
            self.layers = [(self.quantity + q, self.amount + a)]

    def issue(self, q: Decimal) -> Decimal:
        if q <= 0 or q > self.quantity:
            raise AccountingError(
                "INVENTORY_NEGATIVE_NOT_ALLOWED", "출고 가능한 재고가 부족합니다.", 409
            )
        remain = []
        cost = Decimal(0)
        with localcontext() as ctx:
            ctx.prec = 64
            for units, value in self.layers:
                used = min(q, units)
                part = value * used / units
                if units > used:
                    remain.append((units - used, value - part))
                cost += part
                q -= used
            try:
                require_money(cost)
            except ValueError as exc:
                raise AccountingError(
                    "INVENTORY_PRECISION", "금액 반올림 정책 확인이 필요합니다.", 409
                ) from exc
        self.layers = remain
        return cost
