"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";
import { authenticatedRequest } from "@/features/auth/session";
import type { Company } from "@/features/companies/selection-state";
import { displayAmount } from "@/shared/amount";
import { localDate } from "@/shared/calendar";

type Position = {
  id: string;
  journal_id: string;
  settlement_date: string;
  status: string;
  net_allocated: string;
  available_to_apply: string;
  reversal_id: string | null;
  reversal_date: string | null;
  applications: {id: string; journal_id: string; effective_date: string}[];
};

export function SettlementQuery({company}: {company: Company}) {
  const [rows, setRows] = useState<Position[] | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function query(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const params = new URLSearchParams({kind: String(form.get("kind")), as_of: String(form.get("day"))});
    setBusy(true);
    setRows(null);
    setError("");
    try {
      const result = await authenticatedRequest<{data: Position[]}>(`/agent/queries/settlements?${params}`, {
        headers: {"X-Company-ID": company.id},
      });
      setRows(result.data);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "정산 내역을 조회할 수 없습니다.");
    } finally {
      setBusy(false);
    }
  }
  return <section className="panel">
    <h2>정산 취소와 미배분금 조회</h2>
    <form onSubmit={query}>
      <label>구분 <select name="kind">
        {company.permissions.includes("receivable.read") && <option value="AR">수금</option>}
        {company.permissions.includes("payable.read") && <option value="AP">지급</option>}
      </select></label>
      <label>기준일 <input name="day" type="date" defaultValue={localDate()} required /></label>
      <button disabled={busy}>정산 근거 조회</button>
    </form>
    {error && <p role="alert">{error}</p>}
    {rows && !rows.length && <p>기준일까지 확인된 정산이 없습니다.</p>}
    {rows?.map(row => <div key={row.id}>
      <Link href={`/journals#journal-${row.journal_id}`}>{row.settlement_date} 원전표</Link>
      {" · "}{row.status === "REVERSED" ? "취소" : "유효 배분"} {displayAmount(row.net_allocated)}원
      {" · "}미배분 {displayAmount(row.available_to_apply)}원
      {row.reversal_id && <p><Link href={`/journals#journal-${row.reversal_id}`}>{row.reversal_date} 역분개</Link></p>}
      {row.applications.map(item =>
        <p key={item.id}><Link href={`/journals#journal-${item.journal_id}`}>{item.effective_date} 후속 배분</Link></p>)}
    </div>)}
  </section>;
}
