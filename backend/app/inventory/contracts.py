"""사용자가 선택한 단위와 평가법을 품목에 고정한다."""

from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.accounting.transactions.api.schemas import TransactionCreate


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Location(Input):
    code: str = Field(pattern=r"^[A-Z0-9][A-Z0-9_-]{0,39}$")
    name: str = Field(min_length=1, max_length=120)


class Product(Location):
    unit: str = Field(min_length=1, max_length=20)
    method: Literal["FIFO", "MOVING_WEIGHTED_AVERAGE"]
    inventory_account_id: UUID
    cost_account_id: UUID


class Entry(Input):
    item_id: UUID
    warehouse_id: UUID
    source_id: UUID
    expected_version: int = Field(ge=1)
    kind: Literal["RECEIPT", "ISSUE"]
    quantity: Decimal = Field(gt=0, max_digits=19, decimal_places=4)

    @field_validator("quantity", mode="before")
    @classmethod
    def exact(cls, value: object) -> object:
        return TransactionCreate.no_float(value)


class ConversionInput(Input):
    item_id: UUID
    from_unit: str = Field(min_length=1, max_length=20)
    factor: Decimal = Field(gt=0, max_digits=19, decimal_places=4)
    effective_from: date
    effective_to: date | None = None

    @field_validator("factor", mode="before")
    @classmethod
    def exact(cls, value: object) -> object:
        return TransactionCreate.no_float(value)


class TransferInput(Input):
    item_id: UUID
    from_warehouse_id: UUID
    to_warehouse_id: UUID
    occurred_on: date
    input_quantity: Decimal = Field(gt=0, max_digits=19, decimal_places=4)
    input_unit: str = Field(min_length=1, max_length=20)
    reason: str = Field(min_length=1, max_length=500)
    evidence_id: UUID | None = None

    @field_validator("input_quantity", mode="before")
    @classmethod
    def exact(cls, value: object) -> object:
        return TransactionCreate.no_float(value)


class TransferApproval(Input):
    expected_version: Literal[1]


class CountInput(Input):
    item_id: UUID
    warehouse_id: UUID
    occurred_on: date
    kind: Literal["COUNT", "SCRAP", "SHRINKAGE"]
    counted_quantity: Decimal = Field(ge=0, max_digits=19, decimal_places=4)
    evidence_id: UUID
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("counted_quantity", mode="before")
    @classmethod
    def exact(cls, value: object) -> object:
        return TransactionCreate.no_float(value)


class CountReview(TransferApproval):
    expense_account_id: UUID | None = None


class ReturnInput(Input):
    original_move_id: UUID
    note_id: UUID
    expected_version: int = Field(ge=1)
    source_id: UUID
