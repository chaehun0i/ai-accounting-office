// 전표에서 마감과 승인본 내보내기로 이동할 때 원천 식별자를 유지하는지 확인한다.
import assert from "node:assert/strict";
import test from "node:test";
import { approvedReportLink, journalLink, periodLink, readJourney } from "../src/features/reporting/journey.ts";

const company = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa";
const another = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb";
const period = "11111111-1111-1111-1111-111111111111";
const snapshot = "22222222-2222-2222-2222-222222222222";
const digest = "a".repeat(64);
const params = (href: string) => new URL(href, "https://local.test").searchParams;

test("journal and month-close links retain the exact source and period", () => {
  assert.equal(journalLink(snapshot), `/journals#journal-${snapshot}`);
  for (const path of ["/closing", "/financial-statements", "/reports"] as const) {
    assert.deepEqual(readJourney(params(periodLink(path, company, period)), company), {
      period, target: null, invalid: false,
    });
  }
});

test("the export handoff pins the selected approval and rejects foreign or incomplete context", () => {
  const query = params(approvedReportLink(company, period, snapshot, 3, digest));
  assert.deepEqual(readJourney(query, company), {
    period, target: { approved_snapshot_id: snapshot, expected_version: 3, expected_review_digest: digest },
    invalid: false,
  });
  assert.deepEqual(readJourney(query, another), { period: null, target: null, invalid: true });
  query.delete("digest");
  assert.deepEqual(readJourney(query, company), { period, target: null, invalid: true });
  assert.deepEqual(readJourney(new URLSearchParams(), company), { period: null, target: null, invalid: false });
});
