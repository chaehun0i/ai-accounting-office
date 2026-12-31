// 채권·채무 원금과 개별 정산 내역을 구분해 남은 의무를 표시한다.
import { money, units } from "../accounting/journal-model.ts";

export type Obligation = {
  id: string; counterparty_name: string; origin_date: string; due_date: string;
  original_amount: string; outstanding_amount: string; status: string; version: number;
  origin_journal_id: string | null; source_transaction_id: string | null; import_id: string | null;
  evidence_ids: string[];
};
export type Settlement = {
  id: string; journal_entry_id: string; settlement_date: string; total_amount: string;
  reversal_id?: string | null; reversal_status?: string | null; reversal_date?: string | null;
  status: string; version: number; unapplied_amount: string;
  applications?: { id: string; journal_id: string; effective_date: string; reason: string;
    lines: { target_id: string; allocated_amount: string }[] }[];
  allocations: { target_id: string; allocated_amount: string; expected_version: number }[];
};
export const financeStatus: Record<string, string> = {
  OPEN: "미결제", PARTIAL: "일부 결제", SETTLED: "결제 완료", WRITEOFF: "상각",
  CANCELLED: "취소", DRAFT: "배분 작성 중", CONFIRMED: "배분 확정", UNAPPLIED: "미배분액 있음",
};
export function allocationSummary(total: string, amounts: string[]) {
  // 소수점 네 자리를 정수 단위로 바꿔 배분액을 더한다. 음수 잔액은 초과 배분이다.
  const allocated = amounts.reduce((sum, amount) => sum + units(amount || "0"), 0n);
  const unapplied = units(total) - allocated;
  return { allocated: money(allocated), unapplied: money(unapplied), valid: unapplied >= 0n };
}
export function collected(value: Obligation) {
  return money(units(value.original_amount) - units(value.outstanding_amount));
}
export function agingLabel(due: string, asOf: string) {
  const days = Math.floor((Date.parse(asOf) - Date.parse(due)) / 86400000);
  return days <= 0 ? "기한 전" : days <= 30 ? "1~30일 경과" : days <= 60 ? "31~60일 경과" : days <= 90 ? "61~90일 경과" : "90일 초과";
}

// 초안 배분액은 기표된 현금과 구분한다. 확정 후 대상 버전은 잔액 갱신으로 달라질 수 있다.
export function reversalEffective(value: Settlement, asOf: string) {
  return value.status !== "DRAFT" && value.reversal_status === "POSTED" &&
    !!value.reversal_date && value.reversal_date >= value.settlement_date && value.reversal_date <= asOf;
}

export function allocationReview(value: Settlement, targets: Map<string, Obligation>, asOf = "") {
  const draft = value.status === "DRAFT";
  const stale = draft && value.allocations.some(line =>
    targets.get(line.target_id)?.version !== line.expected_version);
  const applications = (value.applications ?? []).filter(entry => entry.effective_date <= asOf);
  const total = allocationSummary(value.total_amount, [
    ...value.allocations.map(line => line.allocated_amount),
    ...applications.flatMap(entry => entry.lines.map(line => line.allocated_amount)),
  ]);
  const messages: string[] = [];
  const reversed = reversalEffective(value, asOf);
  if (reversed) messages.push("역분개가 기표되어 기존 배분이 취소되었습니다.");
  else if (value.reversal_id) messages.push("기준일에 취소가 반영되지 않았습니다. 역분개 기표 상태와 일자를 확인하세요.");
  if (stale) messages.push("배분 대상이 변경됐습니다. 최신 잔액 확인 후 다시 저장하세요.");
  if (draft) messages.push("배분 검토와 확정이 필요합니다.");
  if (!draft && !reversed && units(total.unapplied) > 0n) messages.push("미배분액의 후속 처리 근거를 확인하세요.");
  if (value.allocations.some(line => targets.get(line.target_id)?.status === "PARTIAL"))
    messages.push("부분 정산 후 남은 잔액을 확인하세요.");
  return { stale, messages, allocated: reversed ? "0" : total.allocated, unapplied: reversed ? "0" : total.unapplied, reversed };
}
