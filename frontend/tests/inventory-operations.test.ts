import assert from "node:assert/strict";
import test from "node:test";
import { inventoryOperationBody } from "../src/features/accounting/inventory-operations-model.ts";

test("이동 요청의 소수 수량을 원문으로 보존하고 빈 증빙은 보내지 않는다", () => {
  const form = new FormData();
  form.set("input_quantity", "999999999999999.1234");
  form.set("input_unit", "묶음");
  form.set("evidence_id", "");
  assert.deepEqual(JSON.parse(inventoryOperationBody(form)), {
    input_quantity: "999999999999999.1234",
    input_unit: "묶음",
  });
});

test("승인 버전은 정수로 전달하고 실사 수량 0은 누락시키지 않는다", () => {
  const form = new FormData();
  form.set("expected_version", "1");
  form.set("counted_quantity", "0");
  assert.deepEqual(JSON.parse(inventoryOperationBody(form)), {
    expected_version: 1,
    counted_quantity: "0",
  });
});
