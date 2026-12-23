"""사용자가 선택한 단위와 평가법을 품목에 고정한다."""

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
