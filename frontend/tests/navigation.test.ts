// 메뉴와 업무 경로가 같은 화면을 가리키고 권한 조건을 따르는지 확인한다.
import assert from "node:assert/strict";
import test from "node:test";
import { canVisit, officeRoutes } from "../src/features/navigation/routes.ts";

test("업무마다 독립 경로를 제공하고 회사 선택은 권한 없이 열 수 있습니다", () => {
  assert.equal(new Set(officeRoutes.map(route => route.href)).size, officeRoutes.length);
  assert.ok(canVisit("/companies", []));
  assert.ok(canVisit("/", []));
  assert.equal(canVisit("/unknown", []), false);
});

test("메뉴와 직접 URL 진입은 같은 서버 permission 계약을 사용합니다", () => {
  assert.ok(canVisit("/inventory", ["inventory.read"]));
  assert.equal(canVisit("/inventory", ["journal.read"]), false);
  assert.ok(canVisit("/fixed-assets", ["asset.read"]));
  assert.equal(canVisit("/fixed-assets", ["ledger.read"]), false);
  assert.ok(canVisit("/bank-reconciliation", ["reconciliation.read"]));
  assert.ok(canVisit("/card-reconciliation", ["reconciliation.read"]));
  assert.equal(canVisit("/bank-reconciliation", ["account.read"]), false);
  assert.equal(canVisit("/journals", []), false);
  assert.ok(canVisit("/journals", ["journal.read"]));
  assert.equal(canVisit("/transactions", ["journal.read"]), false);
  assert.ok(canVisit("/ledger", ["ledger.read"]));
  assert.ok(canVisit("/trial-balance", ["ledger.read"]));
  assert.ok(canVisit("/business-documents", ["invoice.read"]));
  assert.ok(canVisit("/closing", ["period.read"]));
  assert.ok(canVisit("/financial-statements", ["financial_statement.read"]));
  assert.ok(canVisit("/ai-team", ["period.read"]));
  assert.ok(canVisit("/ai-team", ["tax.read"]));
  assert.ok(canVisit("/tax-preparation", ["tax.read"]));
  assert.equal(canVisit("/closing", ["tax.read"]), false);
  assert.equal(canVisit("/transactions", ["tax.read"]), false);
  assert.equal(canVisit("/tax-preparation", ["period.read"]), false);
  assert.equal(canVisit("/ai-team", ["financial_statement.read"]), false);
  assert.equal(canVisit("/financial-statements", ["ledger.read"]), false);
  assert.equal(canVisit("/closing", ["ledger.read"]), false);
  assert.equal(canVisit("/business-documents", ["ledger.read"]), false);
  assert.equal(canVisit("/imports", ["account.read"]), false);
});
