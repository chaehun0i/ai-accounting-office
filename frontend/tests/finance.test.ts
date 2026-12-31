// 금액 표현과 정산 상태, 사용자 권한에 따른 후속 행동을 확인한다.
import assert from "node:assert/strict";
import test from "node:test";
import { reversalEffective, allocationReview, allocationSummary, agingLabel, financeStatus } from "../src/features/finance/model.ts";
import { canVisit } from "../src/features/navigation/routes.ts";
import { displayAmount } from "../src/shared/amount.ts";

test("금액은 큰 수도 손실 없이 쉼표와 필요한 소수부만 표시합니다", () => {
  assert.equal(displayAmount("1650000.0000"), "1,650,000");
  assert.equal(displayAmount("999999999999999.1234"), "999,999,999,999,999.1234");
  assert.equal(displayAmount("-12.3400"), "-12.34");
  assert.equal(displayAmount("-0.3400"), "-0.34");
  assert.equal(displayAmount("잘못된 입력"), "금액 확인 필요");
});

test("복수 배분과 미배분액은 정수 소수점 단위로 계산합니다", () => {
  assert.deepEqual(allocationSummary("6000000", ["4000000", "2000000"]), {
    allocated: "6000000.0000", unapplied: "0.0000", valid: true,
  });
  assert.equal(allocationSummary("1.0000", ["0.1", "0.2"]).unapplied, "0.7000");
  assert.equal(allocationSummary("100", ["101"]).valid, false);
  assert.throws(() => allocationSummary("100", ["잘못된 입력"]));
});

test("기한과 업무 상태를 사용자용 한국어로 표시합니다", () => {
  assert.equal(agingLabel("2026-01-01", "2026-01-31"), "1~30일 경과");
  assert.equal(agingLabel("2026-01-01", "2026-02-01"), "31~60일 경과");
  assert.equal(agingLabel("2026-01-31", "2026-01-31"), "기한 전");
  assert.equal(financeStatus.PARTIAL, "일부 결제");
  assert.equal(financeStatus.UNAPPLIED, "미배분액 있음");
});

test("채권과 채무 메뉴는 각각 서버 권한에 연결됩니다", () => {
  assert.equal(canVisit("/receivables", []), false);
  assert.equal(canVisit("/payables", ["receivable.read"]), false);
  assert.equal(canVisit("/receivables", ["receivable.read"]), true);
  assert.equal(canVisit("/payables", ["payable.read"]), true);
});

test("초안 버전 충돌과 확정 미배분, 역분개를 구분한다", () => {
  const item = {id:"s",journal_entry_id:"j",settlement_date:"2026-01-01",version:1,
    status:"DRAFT",total_amount:"100",unapplied_amount:"30",
    allocations:[{target_id:"o",allocated_amount:"70",expected_version:1}]};
  assert.equal(allocationReview(item, new Map()).stale, true);
  const result = allocationReview({...item,status:"UNAPPLIED",reversal_id:"r"}, new Map());
  assert.equal(result.stale,false);
  assert.equal(result.allocated,"70.0000");
  assert.match(result.messages.join(" "),/역분개.*미배분/);
});

test("정산 취소는 기표된 역분개일 이후의 기준일에만 적용된다", () => {
  const value = {
    id: "settlement", journal_entry_id: "original", settlement_date: "2026-01-02",
    total_amount: "80", unapplied_amount: "20", status: "UNAPPLIED",
    version: 2, allocations: [], reversal_date: "2026-01-03", reversal_status: "POSTED",
  };
  assert.equal(reversalEffective(value, "2026-01-02"), false);
  assert.equal(reversalEffective(value, "2026-01-03"), true);
  assert.equal(reversalEffective({ ...value, reversal_status: "DRAFT" }, "2026-01-31"), false);
});
