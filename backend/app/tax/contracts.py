from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

Money = Annotated[Decimal, Field(ge=0, max_digits=19, decimal_places=4)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class ProfileCreate(Input):
    taxpayer_type: Literal["INDIVIDUAL_BUSINESS", "CORPORATION"]
    tax_regime: Literal["VAT_GENERAL", "VAT_SIMPLIFIED", "VAT_EXEMPT"]
    effective_from: date
    effective_to: date | None = None
    source: str = Field(min_length=1, max_length=200)
    has_employees: bool = False
    pays_business_income: bool = False
    pays_other_income: bool = False
    uses_daily_workers: bool = False
    has_exports: bool = False
    has_exempt_sales: bool = False

    @model_validator(mode="after")
    def valid_profile(self) -> Self:
        if self.effective_to and self.effective_to < self.effective_from:
            raise ValueError("유효기간 종료일을 확인해 주세요.")
        if self.taxpayer_type == "CORPORATION" and self.tax_regime == "VAT_SIMPLIFIED":
            raise ValueError("법인 간이과세 프로필을 사용할 수 없습니다.")
        return self


class Profile(ProfileCreate):
    id: UUID
    version: int
    created_by: UUID
    created_at: datetime


class PeriodCreate(Input):
    tax_type: Literal["VAT", "WITHHOLDING", "INCOME", "CORPORATE"]
    period_start: date
    period_end: date

    @model_validator(mode="after")
    def valid_period(self) -> Self:
        if self.period_end < self.period_start:
            raise ValueError("신고 준비기간 종료일을 확인해 주세요.")
        return self


class Period(PeriodCreate):
    id: UUID
    created_by: UUID
    created_at: datetime


class VatCreate(Input):
    transaction_id: UUID
    tax_category: Literal["TAXABLE", "ZERO_RATED", "EXEMPT", "OUT_OF_SCOPE"]
    supply_amount: Money
    tax_amount: Money
    deductible_status: Literal["DEDUCTIBLE", "NON_DEDUCTIBLE", "REVIEW_REQUIRED", "NOT_APPLICABLE"]
    reason_code: str = Field(min_length=1, max_length=80)
    evidence_id: UUID | None = None
    rule_reference: str = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def valid_category(self) -> Self:
        if self.tax_category != "TAXABLE" and self.tax_amount != 0:
            raise ValueError("비과세·영세율·범위 외 항목의 세액은 0이어야 합니다.")
        if self.tax_category != "TAXABLE" and self.deductible_status == "DEDUCTIBLE":
            raise ValueError("공제대상 과세 매입인지 확인해 주세요.")
        return self


class WithholdingCreate(Input):
    transaction_id: UUID
    payee_id: UUID
    income_type: Literal["EMPLOYMENT_INCOME", "BUSINESS_INCOME", "OTHER_INCOME", "DAILY_WORKER"]
    gross_amount: Money
    taxable_base: Money
    withholding_tax: Money
    local_tax: Money
    evidence_id: UUID | None = None
    rule_reference: str = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def valid_amounts(self) -> Self:
        if self.taxable_base > self.gross_amount:
            raise ValueError("과세표준은 총지급액을 초과할 수 없습니다.")
        if self.withholding_tax + self.local_tax > self.gross_amount:
            raise ValueError("원천세 합계는 총지급액을 초과할 수 없습니다.")
        return self


class VatRequest(VatCreate):
    # 부가세 등록 시 원거래 버전과 세무 사실의 정정 차수를 구분한다.
    expected_transaction_version: int | None = Field(default=None, ge=1)
    expected_fact_revision: int | None = Field(default=None, ge=0)


class WithholdingRequest(WithholdingCreate):
    # 원천세 지급자료를 정정할 때는 검토한 세무 사실의 차수를 함께 보낸다.
    expected_transaction_version: int | None = Field(default=None, ge=1)
    expected_fact_revision: int | None = Field(default=None, ge=0)


class FactRead(Input):
    # 검토자가 정정 이력과 당시 원거래를 대조하는 데 필요한 공통 정보다.
    id: UUID
    revision: int
    period_id: UUID
    transaction_version: int
    source_digest: str
    created_by: UUID
    created_at: datetime


class Vat(VatCreate, FactRead):
    direction: str


class Withholding(WithholdingCreate, FactRead):
    payment_date: date
    net_amount: Decimal


# 같은 검증 코드를 화면, Agent 응답, 인계 명세에서 동일하게 설명한다.
_GUIDANCE = {
    "BANK_UNAVAILABLE": "기간 내 등록 은행 원천 미확인 · 거래 0건을 뜻하지 않습니다.",
    "CARD_UNAVAILABLE": "기간 내 등록 카드 원천 미확인 · 거래 0건을 뜻하지 않습니다.",
    "FINANCE_SCOPE": "현재 대사 근거입니다. 세무 귀속·공제 및 전체 자료 여부는 별도 확인하세요.",
    "FINANCE_OPEN": "미대사 또는 부분 대사 원천의 잔액을 확인하세요.",
    "FINANCE_PENDING": "대사 초안은 확정 합계에 포함하지 않습니다.",
    "FINANCE_RELEASED": "해제된 대사의 후속 처리와 재연결 여부를 확인하세요.",
    "FINANCE_STATUS": "승인·취소·환불·역거래 원천을 원거래와 대조하세요.",
    "FINANCE_CONFLICT": "원천 금액과 확정 배분액이 일치하지 않습니다. 대사를 확인하세요.",
    "BOOK_STALE": "원거래가 변경된 세무 사실을 다시 검토하세요.",
    "BOOK_NO_LINK": "기표 거래에 직접 연결된 기간 내 세무 사실을 확인하지 못했습니다.",
    "BOOK_LIMIT": "장부 검토 전용입니다. 신고·세무조정·처분 및 세액 판정은 제외합니다.",
    "BOOK_PROFILE": "기간 전체의 사업자 유형과 프로필 유효일을 확인하세요.",
    "BOOK_EMPTY": "조회 가능한 기표 원천이 없습니다. 영 잔액으로 간주하지 않습니다.",
    "BOOK_INVALID": "전표 상태와 원장을 다시 확인하세요.",
    "BOOK_EVIDENCE": "증빙 미연결 전표를 기표 근거에서 확인하세요.",
    "BOOK_GAP": "누락 월 또는 부분 기간입니다. 연간 확정 자료로 사용할 수 없습니다.",
    "BOOK_STATEMENT": "현행 마감 차수의 제표 누락 또는 분류 기준 변경을 확인하세요.",
    "BOOK_PROVISIONAL": "미마감·재개 또는 부분 월을 포함한 임시 검토자료입니다.",
    "TAX_INVENTORY_UNAVAILABLE": "등록된 재고 계정이 없어 재고 원천을 검증할 수 없습니다.",
    "TAX_INVENTORY_NO_MOVEMENTS": "수불 근거가 없습니다. 실제 재고가 없다는 뜻은 아닙니다.",
    "TAX_INVENTORY_SCOPE": "회계상 재고 근거입니다. 재합산과 세무 판단은 제외합니다.",
    "TAX_INVENTORY_REVIEW": "수불부에서 미기표, 역분개 및 GL 차이를 확인하세요.",
    "TAX_INVENTORY_MATCHED": "지원 범위에서 재고 보조원장과 GL 잔액이 일치합니다.",
    "ASSET_SCOPE": "취득·정액법 상각만 포함합니다. 처분·손상 및 세무상 인정액은 미검증입니다.",
    "ASSET_PERIOD": "완전한 회계 월과 일치하지 않는 범위는 자산 검증에서 제외합니다.",
    "ASSET_SOURCE_REVERSED": "취득 또는 상각 전표와 역분개를 대조하세요.",
    "ASSET_EVIDENCE": "취득 전표와 증빙을 확인하세요.",
    "ASSET_GL_MISMATCH": "자산 원가와 상각누계액을 원장과 대조하세요.",
    "DEPRECIATION_PENDING": "상각 전표가 기표되었는지 확인하세요.",
    "DEPRECIATION_MISSING": "상각 실행 내역을 확인하세요.",
    "ASSET_DUPLICATE": "취득 전표가 중복 연결되었습니다.",
    "ASSET_EMPTY": "해당 기간 등록 자산 없음 · 전체 자산의 부재를 보장하지 않습니다.",
    "PAYMENT_LINK_UNKNOWN": "정산 연결 미확인 · 미결제 판정이 아닙니다.",
    "PAYMENT_OPEN": "기간 말까지 확정된 배분이 없습니다. 지급·수금 기록을 확인하세요.",
    "PAYMENT_PARTIAL": "기간 말 미결제 잔액을 확인하세요.",
    "PAYMENT_DRAFT": "미확정 배분은 지급 합계에 포함하지 않습니다.",
    "PAYMENT_UNAPPLIED": "배분되지 않은 입출금 잔액을 확인하세요.",
    "PAYMENT_FOLLOWUP": "선수금·선급금 대체 전표와 후속 배분을 확인하세요.",
    "PAYMENT_REVERSAL": "역분개가 있어 정산과 잔액을 재검토해야 합니다.",
    "PAYMENT_EVIDENCE_MISSING": "수금·지급 전표 증빙을 확인하세요.",
    "PAYMENT_SOURCE_MISMATCH": "거래처·금액 또는 원거래 증빙 연결을 대조하세요.",
    "PAYMENT_PENDING": "발생 전표의 승인·기표 상태를 확인하세요.",
    "PAYMENT_ADJUSTMENT": "원거래 조정 내역과 잔액을 대조하세요.",
    "PROFILE_COMPLETE": "기간 전체를 포함하는 세무 프로필을 확인하세요.",
    "DUPLICATE_TRANSACTION": "원거래의 중복 여부를 먼저 확인하세요.",
    "TRANSACTION_STALE": "거래 변경분을 확인하고 세무 사실을 다시 등록하세요.",
    "TRANSACTION_UNCONFIRMED": "거래 준비 상태를 확인하세요.",
    "AMOUNT_MISMATCH": "거래 금액과 등록한 세무 금액을 대조하세요.",
    "EVIDENCE_MISSING": "거래 증빙을 연결한 뒤 세무 사실을 정정하세요.",
    "VAT_TREATMENT_MISSING": "거래의 부가세 분류와 근거를 입력하세요.",
    "DEDUCTION_UNRESOLVED": "공제 여부와 근거를 검토하세요.",
    "VAT_REGIME_REQUIRES_RULE": "과세 유형에 적용할 규칙을 확인하세요.",
    "PAYMENT_COMPLETENESS_UNVERIFIED": "전체 지급 내역과 등록한 지급 건을 대조하세요.",
    "RULES_UNVERIFIED": "공식 규칙의 출처와 적용일을 확인하세요.",
    "REQUIRED_FORMS_UNRESOLVED": "필요한 신고 서식을 세무사와 확인하세요.",
    "ACCOUNTING_ACCEPTANCE_REQUIRED": "회계 원천 반영 여부를 확인하세요.",
    "REVIEW_REQUIRED": "세무사 검토가 필요합니다.",
}


class Check(Input):
    code: str
    severity: Literal["PASS", "WARN", "BLOCK"]
    source_id: UUID | None = None

    # Tool Registry는 직렬화한 결과를 다시 검증하므로 응답 필드를 명시한다.
    guidance: str = ""

    @model_validator(mode="after")
    def explain(self) -> Self:
        self.guidance = (
            "확인 완료"
            if self.severity == "PASS"
            else _GUIDANCE.get(self.code, "검토 근거를 확인하세요.")
        )
        return self


class TransactionSource(Input):
    id: UUID
    transaction_date: date
    direction: str
    status: str
    amount: Decimal
    version: int
    evidence_id: UUID | None
    counterparty_id: UUID | None


class PaymentProof(Input):
    """세무 사실과 직접 연결된 배분의 기간 말 조회 결과. 금액을 세액에 합산하지 않는다."""

    fact_id: UUID
    kind: Literal["AR", "AP"]
    origin_id: UUID | None
    transaction_id: UUID | None
    counterparty_id: UUID | None
    origin_date: date | None
    origin_amount: Decimal | None
    origin_journal_id: UUID | None
    origin_version: int | None
    outstanding: Decimal | None
    settlement_id: UUID | None
    settlement_version: int | None
    settlement_date: date | None
    payment_journal_id: UUID | None
    payment_transaction_id: UUID | None
    payment_amount: Decimal | None
    allocated: Decimal | None
    unapplied: Decimal | None
    status: str
    evidence_ids: tuple[UUID, ...]
    origin_evidence_ids: tuple[UUID, ...]
    reversal_ids: tuple[UUID, ...]
    reversal_date: date | None = None
    applications: tuple[tuple[UUID, date, Decimal], ...] = ()
    issues: tuple[str, ...]


class Sheet(Input):
    """조회 시에만 조립하는 회계 근거. 별도 금액 원장을 저장하지 않는다."""

    title: str
    columns: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]


class Preparation(Input):
    reconciliation_visible: bool = False
    sheets: tuple[Sheet, ...] = ()
    source_authors: tuple[UUID, ...] = Field(default=(), exclude=True)
    details_visible: bool = False
    payment_proofs: tuple[PaymentProof, ...] = ()
    payment_details_allowed: bool = False

    period: Period
    profile_ids: tuple[UUID, ...]
    vat_items: tuple[Vat, ...]
    withholding_items: tuple[Withholding, ...]
    sales_supply: Decimal | None
    purchase_supply: Decimal | None
    purchase_tax: Decimal | None
    output_tax: Decimal | None
    deductible_input_tax: Decimal | None
    vat_balance: Decimal | None
    withholding_tax: Decimal | None
    local_tax: Decimal | None
    net_payments: Decimal | None
    source_digest: str
    checks: tuple[Check, ...]
    status: Literal["NOT_STARTED", "NEEDS_REVIEW"]
    ready_to_file: Literal[False] = False

    package_source_valid: bool
    candidates: tuple[TransactionSource, ...] = ()


class PreparationAction(Input):
    expected_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    format: Literal["CSV", "XLSX", "PDF"] | None = None


class PreparationEvent(Input):
    download_count: int = 0
    last_download_at: datetime | None = None
    includes_inventory: bool = False
    includes_reconciliation: bool = False
    includes_assets: bool = False
    includes_settlements: bool = False
    id: UUID
    actor_id: UUID
    period_id: UUID
    source_digest: str
    created_at: datetime
    format: str | None
    file_sha256: str | None


class ToolTrace(Input):
    id: UUID
    actor_id: UUID
    source_digest: str
    created_at: datetime
    tool_code: str
    package_id: UUID | None
