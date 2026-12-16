"use client";

import { useRef, useState, type FormEvent, type ReactNode } from "react";
import { authenticatedRequest } from "@/features/auth/session";
import { ApiError } from "@/shared/api";

export type Candidate = {
  id: string; transaction_date: string; amount: string; direction: string;
  counterparty_id: string | null; evidence_id: string | null; version: number;
};

type Props = {
  companyId: string;
  path: string;
  title: string;
  children: ReactNode;
  saved: (id: string) => void;
};

function SourceForm({ companyId, path, title, children, saved }: Props) {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const retry = useRef<{ body: string; key: string } | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = event.currentTarget;
    const values = Object.fromEntries(new FormData(form));
    const body = JSON.stringify(values, (_, value) => value === "" ? null : value);
    const command = retry.current?.body === body ? retry.current : { body, key: crypto.randomUUID() };
    retry.current = command;
    setBusy(true);
    setMessage("");
    try {
      const result = await authenticatedRequest<{ id: string }>(path, {
        method: "POST", body,
        headers: { "X-Company-ID": companyId, "Idempotency-Key": command.key },
      });
      retry.current = null;
      form.reset();
      setMessage("저장했습니다. " + result.id);
      saved(result.id);
    } catch (error) {
      setMessage(error instanceof ApiError ? error.message : "저장 결과를 확인하지 못했습니다. 같은 내용으로 다시 시도하세요.");
    } finally {
      setBusy(false);
    }
  }
  return <details><summary>{title}</summary>
    <form onSubmit={submit}><fieldset disabled={busy}>
      {children}
      <button type="submit">{busy ? "저장 중…" : title}</button>
    </fieldset></form>
    {message && <p role="status">{message}</p>}
  </details>;
}

export function SetupForms({ companyId, permissions, saved }: {
  companyId: string; permissions: string[]; saved: (period?: string) => void;
}) {
  return <>
    {permissions.includes("company.tax_profile.update") &&
      <SourceForm companyId={companyId} path="/tax/profiles" title="세무 프로필 등록" saved={() => saved()}>
        <label>사업자 유형<select name="taxpayer_type" required defaultValue="">
          <option value="">선택</option><option value="CORPORATION">법인</option>
          <option value="INDIVIDUAL_BUSINESS">개인사업자</option>
        </select></label>
        <label>과세 유형<select name="tax_regime" required defaultValue="">
          <option value="">선택</option><option value="VAT_GENERAL">일반</option>
          <option value="VAT_SIMPLIFIED">간이</option><option value="VAT_EXEMPT">면세</option>
        </select></label>
        <label>적용 시작일<input name="effective_from" type="date" required /></label>
        <label>적용 종료일<input name="effective_to" type="date" /></label>
        <label>확인 근거<input name="source" required maxLength={200} /></label>
        {Object.entries({
          has_employees: "직원", pays_business_income: "사업소득 지급", pays_other_income: "기타소득 지급",
          uses_daily_workers: "일용직", has_exports: "수출", has_exempt_sales: "면세 매출",
        }).map(([name, label]) => <label key={name}><input type="checkbox" name={name} value="true" />{label}</label>)}
      </SourceForm>}
    {permissions.includes("tax.filing.calculate") &&
      <SourceForm companyId={companyId} path="/tax/periods" title="세무 기간 등록" saved={saved}>
        <label>자료 유형<select name="tax_type"><option value="VAT">부가세</option>
          <option value="WITHHOLDING">원천세</option></select></label>
        <label>시작일<input name="period_start" type="date" required /></label>
        <label>종료일<input name="period_end" type="date" required /></label>
      </SourceForm>}
  </>;
}

export function FactForm({ companyId, periodId, vat, candidates, saved }: {
  companyId: string; periodId: string; vat: boolean; candidates: Candidate[]; saved: () => void;
}) {
  const [transaction, select] = useState("");
  const selected = candidates.find(row => row.id === transaction);
  const amounts = vat ? { supply_amount: "공급가액", tax_amount: "세액" } :
    { gross_amount: "총지급액", taxable_base: "과세표준", withholding_tax: "원천세", local_tax: "지방세" };
  return <SourceForm companyId={companyId} path={"/tax/periods/" + periodId + (vat ? "/vat" : "/withholding")}
    title={vat ? "부가세 거래 등록·정정" : "원천세 지급자료 등록·정정"} saved={saved}>
    <p>같은 거래를 다시 등록하면 새 revision으로 정정됩니다.</p>
    {candidates.length ? <label>대상 거래<select name="transaction_id" value={transaction} required
      onChange={event => select(event.target.value)}>
      <option value="">거래 선택</option>
      {candidates.map(row => <option key={row.id} value={row.id}>
        {row.transaction_date} · {row.direction === "INFLOW" ? "입금" : "출금"} · {row.amount}원 · {row.id}
      </option>)}
    </select></label> : <label>회계 담당자가 전달한 거래 ID<input name="transaction_id" required /></label>}
    <fieldset key={transaction}>
      {selected && <input type="hidden" name="expected_transaction_version" value={selected.version} />}
      {vat ? <>
        <label>세무 분류<select name="tax_category" required defaultValue="">
          <option value="">선택</option><option value="TAXABLE">과세</option><option value="ZERO_RATED">영세율</option>
          <option value="EXEMPT">면세</option><option value="OUT_OF_SCOPE">과세 범위 외</option>
        </select></label>
        <label>공제 상태<select name="deductible_status" required defaultValue="">
          <option value="">선택</option><option value="NOT_APPLICABLE">해당 없음</option>
          <option value="REVIEW_REQUIRED">검토 필요</option><option value="DEDUCTIBLE">공제</option>
          <option value="NON_DEDUCTIBLE">불공제</option>
        </select></label>
        <label>사유 코드<input name="reason_code" maxLength={80} required /></label>
      </> : <>
        <label>지급 대상 ID<input name="payee_id" defaultValue={selected?.counterparty_id ?? ""} required /></label>
        <label>소득 구분<select name="income_type" required defaultValue="">
          <option value="">선택</option><option value="EMPLOYMENT_INCOME">근로</option>
          <option value="BUSINESS_INCOME">사업</option><option value="OTHER_INCOME">기타</option>
          <option value="DAILY_WORKER">일용</option>
        </select></label>
      </>}
      {Object.entries(amounts).map(([name, label]) => <label key={name}>{label}
        <input name={name} inputMode="decimal" pattern="[0-9]+([.][0-9]{1,4})?" required />
      </label>)}
      <label>증빙 ID<input name="evidence_id" defaultValue={selected?.evidence_id ?? ""} /></label>
      <label>검토 근거<input name="rule_reference" maxLength={200} required /></label>
    </fieldset>
  </SourceForm>;
}
