"""조회 전용 도구로 실제 수불부와 동일한 기간·원천 해시를 전달한다."""

from datetime import date
from typing import Any

from pydantic import BaseModel

from app.inventory.service import InventoryService
from app.tools.contracts import Input, Result, ToolContext, ToolDefinition


class InventoryQuery(Input):
    start: date
    end: date


def definition(service: InventoryService) -> ToolDefinition:
    def handler(context: ToolContext, raw: BaseModel) -> BaseModel:
        query = InventoryQuery.model_validate(raw)
        data = service.report(context.principal, context.company_id, query.start, query.end)
        return Result[dict[str, Any]](as_of=query.end, data=data, warnings=data["issues"])

    return ToolDefinition(
        "inventory.valuation.read",
        "재고 수불과 기말 평가 및 원장 차이를 조회합니다.",
        "inventory.read",
        InventoryQuery,
        Result[dict[str, Any]],
        handler,
    )
