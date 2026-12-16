// 이전 결산 실행을 선택했거나 검사 결과가 오래되었으면 승인 인계를 차단하는지 확인한다.
import assert from "node:assert/strict";
import test from "node:test";
import { canSubmitReviewedClosing } from "../src/features/closing/submission-readiness.ts";

test("검토한 활성 결산 실행만 승인 요청으로 인계한다", () => {
  const ready = { run_id: "current", run_status: "ACTIVE", period_status: "CLOSING",
    stale: false, blocker_count: 0 };
  assert.equal(canSubmitReviewedClosing(ready, "current"), true);
  assert.equal(canSubmitReviewedClosing(ready, "previous"), false);
  assert.equal(canSubmitReviewedClosing({ ...ready, stale: true }, "current"), false);
  assert.equal(canSubmitReviewedClosing({ ...ready, blocker_count: 1 }, "current"), false);
  assert.equal(canSubmitReviewedClosing({ ...ready, period_status: "CLOSED" }, "current"), false);
  assert.equal(canSubmitReviewedClosing({ ...ready, run_status: "SUBMITTED" }, "current"), false);
});
