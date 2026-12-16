// 선택한 회사의 시범 운영에서 기간별 준비 상태와 독립 검토 근거를 확인한다.
"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { authenticatedRequest } from "@/features/auth/session";
import type { Company } from "@/features/companies/selection-state";
import { CompanyPage } from "@/features/navigation/office-shell";
import { periodLink } from "@/features/reporting/journey";
import type { Period } from "@/features/reporting/model";
import { ApiError } from "@/shared/api";

type Report = { id: string; period_id: string; report_code: string; status: string; format: string };
type Event = {
  id: string; request_id: string | null; report_id: string | null; status: string;
  source_digest: string; actor_id: string; reason: string; created_at: string; blockers: string[];
  statement_id: string | null; artifact_digest: string | null;
};
type State = { source_digest: string; actor_id: string; blockers: string[]; events: Event[] };
const errorMessage = (error: unknown) => error instanceof ApiError ? error.message : "Pilot 정보를 확인하지 못했습니다.";

function PeriodPilot({ company, period }: { company: Company; period: string }) {
  const [reports, setReports] = useState<Report[]>([]);
  const [report, setReport] = useState("");
  const [snapshot, setSnapshot] = useState<{ report: string; state: State } | null>(null);
  const [revision, refresh] = useState(0);
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const retry = useRef<{ body: string; key: string } | null>(null);
  const state = snapshot?.report === report ? snapshot.state : null;
  const path = `/accounting-pilot/${period}`;
  useEffect(() => {
    let active = true;
    authenticatedRequest<Report[]>("/reports/generations", { headers: { "X-Company-ID": company.id } })
      .then(values => { if (active) setReports(values.filter(value => value.period_id === period && value.report_code === "FINANCIAL_STATEMENT_SET" && value.status === "COMPLETED")); })
      .catch(error => { if (active) setError(errorMessage(error)); });
    return () => { active = false; };
  }, [company.id, period, revision]);
  useEffect(() => {
    let active = true;
    const query = report ? `?report_id=${encodeURIComponent(report)}` : "";
    authenticatedRequest<State>(path + query, { headers: { "X-Company-ID": company.id } })
      .then(state => { if (active) setSnapshot({ report, state }); })
      .catch(error => { if (active) setError(errorMessage(error)); });
    return () => { active = false; };
  }, [company.id, path, report, revision]);

  async function record(request?: string, decision?: "PASS" | "REJECTED") {
    if (!state || busy || !reason.trim()) return;
    const body = JSON.stringify({ reason, expected_digest: state.source_digest, report_id: report || null, request_id: request, decision });
    const command = retry.current?.body === body ? retry.current : { body, key: crypto.randomUUID() };
    retry.current = command;
    setBusy(true);
    setError("");
    try {
      await authenticatedRequest(path, {
        method: "POST",
        headers: { "X-Company-ID": company.id, "Idempotency-Key": command.key },
        body: command.body,
      });
      retry.current = null;
      setReason("");
    } catch (error) {
      setError(errorMessage(error));
    } finally {
      setSnapshot(null);
      refresh(value => value + 1);
      setBusy(false);
    }
  }
  const decided = new Set(state?.events.map(event => event.request_id));
  return <section>
    <nav aria-label="Pilot 후속 작업">
      <Link href="/onboarding">회계 준비</Link>{" · "}
      <Link href="/journals">전표 및 승인</Link>{" · "}
      <Link href="/bank-reconciliation">은행 대사</Link>{" · "}
      <Link href="/receivables">채권</Link>{" · "}
      <Link href="/payables">채무</Link>{" · "}
      <Link href={periodLink("/closing", company.id, period)}>월마감</Link>{" · "}
      <Link href={periodLink("/financial-statements", company.id, period)}>재무제표 승인</Link>{" · "}
      <Link href={periodLink("/reports", company.id, period)}>보고서 센터</Link>
    </nav>
    <label>승인 세트 Export <select disabled={busy} value={report} onChange={event => { setSnapshot(null); setReport(event.target.value); }}>
      <option value="">파일 선택</option>
      {reports.map(report => <option key={report.id} value={report.id}>{report.format} · {report.id}</option>)}
    </select></label>
    <button type="button" disabled={busy} onClick={() => { setSnapshot(null); refresh(value => value + 1); }}>원천 재검증</button>
    {error && <p role="alert">{error}</p>}
    {!state && !error && <p role="status">검증 결과를 불러오는 중…</p>}
    {state && <>
      {state.blockers.length ? <ul aria-label="현재 차단 사유">{state.blockers.map(code => <li key={code}>{code}</li>)}</ul> : <p>독립 검토 요청 가능</p>}
      <label>기록 근거 <textarea value={reason} maxLength={1000} onChange={event => setReason(event.target.value)} /></label>
      {company.permissions.includes("financial_statement.generate") && <button type="button" disabled={busy || !reason.trim()} onClick={() => void record()}>
        {state.blockers.length ? "차단 기록 저장" : "독립 검토 요청"}
      </button>}
      <h2>Pilot 실행과 검토 이력</h2>
      <ul>{state.events.map(event => {
        const matching = event.source_digest === state.source_digest && event.report_id === (report || null);
        const reviewable = matching && event.actor_id !== state.actor_id && event.status === "REVIEW_REQUIRED" && !decided.has(event.id);
        return <li key={event.id}>
          <p>{event.status} · {event.created_at} · {matching ? "현재 원천" : "과거 또는 다른 원천"}</p>
          <p>{event.reason}</p>
          {event.blockers.length > 0 && <p>당시 차단 사유 {event.blockers.join(", ")}</p>}
          {event.statement_id && <p>제표 revision <code>{event.statement_id}</code></p>}
          {event.artifact_digest && <p>Export SHA-256 <code>{event.artifact_digest}</code></p>}
          {company.permissions.includes("financial_statement.approve") && reviewable && <>
            <button type="button" disabled={busy || !reason.trim()} onClick={() => void record(event.id, "PASS")}>검토 통과</button>
            <button type="button" disabled={busy || !reason.trim()} onClick={() => void record(event.id, "REJECTED")}>반려</button>
          </>}
        </li>;
      })}</ul>
    </>}
  </section>;
}

function Workspace({ company }: { company: Company }) {
  const [periods, setPeriods] = useState<Period[]>([]);
  const [period, setPeriod] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    authenticatedRequest<Period[]>("/closing/periods", { headers: { "X-Company-ID": company.id } })
      .then(periods => { if (active) setPeriods(periods); })
      .catch(error => { if (active) setError(errorMessage(error)); });
    return () => { active = false; };
  }, [company.id]);
  return <>
    <h1>회계 Pilot</h1>
    <p>내부 검증용 · 실제 고객 장부 미검증</p>
    <label>회계 기간 <select value={period} onChange={event => setPeriod(event.target.value)}>
      <option value="">기간 선택</option>
      {periods.map(period => <option key={period.id} value={period.id}>{period.start_date} – {period.end_date} · {period.status}</option>)}
    </select></label>
    {error && <p role="alert">{error}</p>}
    {period && <PeriodPilot key={period} company={company} period={period} />}
  </>;
}

export default function Page() {
  return <CompanyPage href="/accounting-pilot">{company => <Workspace key={company.id} company={company} />}</CompanyPage>;
}
