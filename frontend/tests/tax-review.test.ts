import assert from "node:assert/strict";
import test from "node:test";
import { reviewRows } from "../src/features/tax-preparation/facts.ts";

const source = {
  id: "fact", revision: 2, transaction_id: "source", transaction_version: 1,
  source_digest: "digest", evidence_id: null, rule_reference: "내부 검토",
};

test("매입 검토에서 공급가액과 공제 사유를 원천 그대로 표시한다", () => {
  const rows = Object.fromEntries(reviewRows({
    ...source, direction: "OUTFLOW", tax_category: "TAXABLE", deductible_status: "REVIEW_REQUIRED",
    supply_amount: "123456789012345.1234", tax_amount: "0.0000", reason_code: "CHECK",
  }));
  assert.equal(rows["거래 구분"], "매입");
  // 부동소수점으로 변환하면 끝자리가 달라지는 금액으로 원문 보존을 확인한다.
  assert.equal(rows["공급가액"], "123456789012345.1234");
  assert.equal(rows["사유"], "CHECK");
  assert.equal(rows["공제 상태"], "REVIEW_REQUIRED");
});

test("지급 검토는 등록된 원천세와 순지급액을 구분한다", () => {
  const rows = Object.fromEntries(reviewRows({
    ...source, payment_date: "2026-01-01", payee_id: "payee", income_type: "OTHER_INCOME",
    gross_amount: "100.1234", taxable_base: "100", withholding_tax: "11", local_tax: "1",
    net_amount: "88.1234",
  }));
  // 지방세까지 합산한 값이 원천세 항목에 잘못 표시되지 않는지 확인한다.
  assert.equal(rows["원천세"], "11");
  assert.equal(rows["순지급액"], "88.1234");
  assert.equal(rows["지급 대상"], "payee");
});
