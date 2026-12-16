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
