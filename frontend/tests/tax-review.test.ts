import assert from "node:assert/strict";
import test from "node:test";
import { packageAccessProblem, paymentValue, canReadSettlement, reviewRows, requestProblem, checkOrigin, scopeLabel } from "../src/features/tax-preparation/facts.ts";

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

test("미등록·부분 지급 범위를 구분하고 미비자료를 거래와 연결한다", () => {
  assert.match(scopeLabel(0, true), /확인되지/);
  assert.match(scopeLabel(2, false), /2건.*미검증/);
  assert.match(scopeLabel(1, true), /미분류/);
  const facts = [{...source, id: "fact", transaction_id: "tx", revision: 3}];
  assert.equal(checkOrigin(facts, "fact"), "거래 tx · 세무 사실 fact · 차수 3");
  assert.equal(checkOrigin(facts, "tx"), checkOrigin(facts, "fact"));
  assert.equal(checkOrigin(facts, "unknown"), "원천 unknown");
  assert.equal(checkOrigin(facts, null), null);
});

test("서울 기준 연도 경계에서 지난달과 이번 분기를 대조하고 미지원 요청을 거부한다", () => {
  const now = new Date("2026-12-31T15:00:00Z");
  const vat = {tax_type: "VAT", period_start: "2027-01-01", period_end: "2027-03-31"} as const;
  const payment = {tax_type: "WITHHOLDING", period_start: "2026-12-01", period_end: "2026-12-31"} as const;
  assert.equal(requestProblem("이번 분기 은행·카드 미대사 확인", vat, now), null);
  assert.ok(requestProblem("은행 대사 확정", vat, now));
  assert.equal(requestProblem("이번 분기 부가세 자료 준비", vat, now), null);
  assert.equal(requestProblem("지난달 원천세 지급자료와 미비 증빙", payment, now), null);
  assert.equal(requestProblem("매입 거래 중 증빙 누락 확인", vat, now), null);
  assert.ok(requestProblem("지난달 부가세", vat, now));
  assert.ok(requestProblem("이번 분기 부가세", payment, now));
  assert.ok(requestProblem("세무자료 신고 제출", vat, now));
  assert.ok(requestProblem("올해 손익 검토자료", vat, now));
});

test("정산 근거는 미확인과 영 잔액을 구분하고 상세 권한을 모두 요구한다", () => {
  assert.equal(paymentValue(null), "미확인");
  assert.equal(paymentValue("0.0000"), "0.0000");
  const rights = ["receivable.read", "payable.read", "journal.read", "evidence.read"];
  assert.equal(canReadSettlement(rights), true);
  for (const code of rights) assert.equal(canReadSettlement(rights.filter(r => r !== code)), false);
});

test("장부와 자산 요청은 선택한 세무 유형 및 서울 기준 기간을 검증한다", () => {
  const now = new Date("2026-12-31T15:00:00Z");
  const book = {tax_type: "CORPORATE", period_start: "2027-01-01", period_end: "2027-12-31"} as const;
  assert.equal(requestProblem("올해 법인세 검토용 회계자료를 준비해 줘", book, now), null);
  assert.equal(requestProblem("이번 기간 상각 명세 검토", book, now), null);
  assert.equal(requestProblem("선택 기간 재고 수불 및 매출원가 조회", book, now), null);
  assert.ok(requestProblem("재고 수불 조회", {...book, tax_type:"VAT"}, now));
  assert.ok(requestProblem("소득세 자료", book, now));
  assert.ok(requestProblem("법인세 세액 계산", book, now));
  assert.ok(requestProblem("올해 법인세 자료", {...book,period_end:"2027-01-31"}, now));
  assert.equal(requestProblem("이번 분기 고정자산 자료", {...book,tax_type:"VAT",period_end:"2027-03-31"}, now),null);
});

test("상세 명세가 있으면 내보내기 권한을 요구하고 일반 요약은 유지한다", () => {
  const summary = { details_visible: false, sheets: [] };
  const bank = { ...summary, sheets: [{ title: "은행·카드 원천" }] };
  assert.equal(packageAccessProblem(false, summary, []), null);
  assert.ok(packageAccessProblem(false, bank, []));
  assert.equal(packageAccessProblem(false, bank, ["report.export"]), null);
  assert.ok(packageAccessProblem(true, summary, ["report.export"]));
  assert.ok(packageAccessProblem(true, { ...summary, details_visible: true }, []));
});
