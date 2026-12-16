// 원거래 버전과 세무 사실의 정정 차수는 서로 독립적으로 바뀐다.
type Source = {
  id: string; revision: number; transaction_id: string; transaction_version: number;
  evidence_id: string | null; source_digest: string; rule_reference: string;
};

export type VatFact = Source & {
  direction: string; tax_category: string; deductible_status: string;
  supply_amount: string; tax_amount: string; reason_code: string;
};
export type PaymentFact = Source & {
  payment_date: string; payee_id: string; income_type: string;
  gross_amount: string; taxable_base: string; withholding_tax: string;
  local_tax: string; net_amount: string;
};
export type Fact = VatFact | PaymentFact;

/**
 * 거래 유형별로 검토자가 대조할 항목을 구성한다.
 * 큰 금액의 소수 자릿수가 손실되지 않도록 서버가 보낸 금액 문자열을 그대로 쓴다.
 * 공제 여부나 순지급액을 화면에서 다시 판단하거나 계산하지 않는다.
 */
export function reviewRows(fact: Fact): [string, string][] {
  if ("tax_category" in fact) return [
    ["거래 구분", fact.direction === "INFLOW" ? "매출" : "매입"],
    ["세무 분류", fact.tax_category], ["공급가액", fact.supply_amount],
    ["세액", fact.tax_amount], ["공제 상태", fact.deductible_status], ["사유", fact.reason_code],
  ];
  return [
    ["지급일", fact.payment_date], ["지급 대상", fact.payee_id], ["소득 구분", fact.income_type],
    ["총지급액", fact.gross_amount], ["과세표준", fact.taxable_base],
    ["원천세", fact.withholding_tax], ["지방세", fact.local_tax], ["순지급액", fact.net_amount],
  ];
}
