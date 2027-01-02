"""지원되는 수불 유형의 평가를 등록·승인·기준일 대사에서 공유한다."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.accounting.journals.domain.errors import AccountingError
from app.inventory.models import Movement, TransferLayer
from app.inventory.valuation import Stock

INCOMING = frozenset({"RECEIPT", "TRANSFER_IN", "SALES_RETURN"})


def transfer_layers(session: Session, company: UUID, transfer: UUID) -> list[TransferLayer]:
    return list(
        session.scalars(
            select(TransferLayer)
            .where(TransferLayer.company_id == company, TransferLayer.transfer_id == transfer)
            .order_by(TransferLayer.position)
        )
    )


def apply_movement(stock: Stock, move: Movement, layers: list[TransferLayer]) -> None:
    if move.kind in ("RECEIPT", "SALES_RETURN"):
        stock.receive(move.quantity, move.amount, move.id)
        return
    if move.kind in ("ISSUE", "COUNT_LOSS", "SCRAP", "SHRINKAGE", "PURCHASE_RETURN"):
        if stock.issue(move.quantity) != move.amount:
            raise AccountingError(
                "INVENTORY_COST_LAYER_INSUFFICIENT", "출고 원가가 달라졌습니다.", 409
            )
        return

    original = [(layer.quantity, layer.amount, layer.origin_id) for layer in layers]
    if not original or (
        sum(layer.quantity for layer in layers) != move.quantity
        or sum(layer.amount for layer in layers) != move.amount
    ):
        raise AccountingError(
            "INVENTORY_TRANSFER_MISMATCH", "이동 수불과 원가층이 일치하지 않습니다.", 409
        )
    if move.kind == "TRANSFER_IN":
        for quantity, amount, origin in original:
            stock.receive(quantity, amount, origin)
    elif stock.take(move.quantity) != original:
        raise AccountingError(
            "INVENTORY_TRANSFER_MISMATCH", "이동 출고의 원가층이 변경되었습니다.", 409
        )
