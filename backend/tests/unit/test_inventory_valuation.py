"""입고 단가가 다른 원가층과 정밀도 경계에서 금액 보존을 확인한다."""

from decimal import Decimal as D

import pytest

from app.accounting.journals.domain.errors import AccountingError
from app.inventory.valuation import Stock


@pytest.mark.parametrize(
    ("method", "first"), [("FIFO", "3.00"), ("MOVING_WEIGHTED_AVERAGE", "6.00")]
)
def test_layers(method, first):
    stock = Stock(method)
    stock.receive(D("2"), D("3"))
    stock.receive(D("2"), D("9"))
    assert stock.issue(D("2.0")) == D(first)
    assert stock.quantity == 2 and stock.issue(D(2)) + D(first) == 12
    assert stock.quantity == stock.amount == 0
    with pytest.raises(AccountingError):
        stock.issue(D(1))


def test_precision():
    stock = Stock("FIFO")
    stock.receive(D(3), D(1))
    with pytest.raises(AccountingError):
        stock.issue(D(1))
    assert stock.amount == 1 and stock.quantity == 3


def test_fractional_fifo_across_layers():
    stock = Stock("FIFO")
    stock.receive(D("1.25"), D("5"))
    stock.receive(D("2.50"), D("20"))
    assert stock.issue(D("1.75")) == D("9")
    assert stock.layers == [(D("2.00"), D("16"))]


def test_fifo_transfer_preserves_origin_and_slices():
    from decimal import Decimal
    from uuid import uuid4

    a, b = uuid4(), uuid4()
    origin, destination = Stock("FIFO"), Stock("FIFO")
    origin.receive(Decimal(5), Decimal(50), a)
    origin.receive(Decimal(5), Decimal(100), b)
    slices = origin.take(Decimal(6))
    assert slices == [(Decimal(5), Decimal(50), a), (Decimal(1), Decimal(20), b)]
    for quantity, amount, source in slices:
        destination.receive(quantity, amount, source)
    assert origin.amount + destination.amount == 150
    assert origin.quantity + destination.quantity == 10
    assert destination.take(Decimal(2)) == [(Decimal(2), Decimal(20), a)]
