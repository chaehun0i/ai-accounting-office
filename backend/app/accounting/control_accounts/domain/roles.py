# 계정명 변경에 영향을 받지 않도록 통제계정의 업무 역할을 고정 코드로 식별한다.
from enum import StrEnum


class ControlAccountRole(StrEnum):
    AR = "AR"
    AP = "AP"
    TAX_INPUT = "TAX_INPUT"
    TAX_OUTPUT = "TAX_OUTPUT"
    BANK_CASH = "BANK_CASH"
    CARD_CLEARING = "CARD_CLEARING"
    CARD_PAYABLE = "CARD_PAYABLE"


ROLE_ACCOUNT_TYPE = {
    ControlAccountRole.AR: "ASSET",
    ControlAccountRole.AP: "LIABILITY",
    ControlAccountRole.TAX_INPUT: "ASSET",
    ControlAccountRole.TAX_OUTPUT: "LIABILITY",
    ControlAccountRole.BANK_CASH: "ASSET",
    ControlAccountRole.CARD_CLEARING: "ASSET",
    ControlAccountRole.CARD_PAYABLE: "LIABILITY",
}
