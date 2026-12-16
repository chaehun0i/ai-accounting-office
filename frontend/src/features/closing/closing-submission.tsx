// 사용자가 검토한 마감 검사 결과를 승인 요청으로 넘긴다. 승인 결정은 별도로 진행한다.
"use client";

import { useEffect, useRef, useState } from "react";
import { authenticatedRequest } from "@/features/auth/session";
import { ApiError } from "@/shared/api";
import { checkLabels } from "./model";
import { canSubmitReviewedClosing, type SubmissionReadiness } from "./submission-readiness";

type Readiness = SubmissionReadiness & {
  source_digest: string;
  checks: { check_code: string; severity: string; amount_impact: string;
    source_type: string | null; source_id: string | null; evidence_ref: string | null }[];
};

export function ClosingSubmission({ companyId, periodId, runId, busy, submit }: {
  companyId: string; periodId: string; runId: string; busy: boolean; submit: (digest: string) => void;
}) {
  const [proposal, setProposal] = useState<Readiness | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), []);

  async function prepare() {
    controller.current?.abort();
    const request = new AbortController();
    controller.current = request;
    setProposal(null); setConfirmed(false); setError(""); setLoading(true);
    try {
      const response = await authenticatedRequest<{ data: Readiness }>(
        `/agent/proposals/closing-submission?period_id=${encodeURIComponent(periodId)}`,
        { headers: { "X-Company-ID": companyId }, signal: request.signal },
      );
      if (!request.signal.aborted) setProposal(response.data);
    } catch (reason) {
      if (!request.signal.aborted) setError(reason instanceof ApiError ? reason.message : "결산 근거를 조회하지 못했습니다.");
    } finally {
      if (!request.signal.aborted) setLoading(false);
    }
  }

  const ready = proposal && canSubmitReviewedClosing(proposal, runId);

  return <div>
    <button type="button" disabled={busy || loading} onClick={() => void prepare()}>
      {loading ? "결산 근거 조회 중…" : "마감 승인 요청 제안 확인"}
    </button>
    {error && <p role="alert">{error}</p>}
    {proposal && <>
      <p role="status">{ready ? "현재 검사 근거로 마감 승인 요청을 제안합니다." : "승인 요청을 제출할 수 없습니다. 최신 결산 실행과 차단 항목을 확인하세요."}</p>
      <ul>{proposal.checks.map((check, index) => <li key={`${check.check_code}:${index}`}>
        {checkLabels[check.check_code] ?? check.check_code} · {check.severity} · 영향 금액 {check.amount_impact}
        {check.source_id && <> · {check.source_type} {check.source_id}</>}
        {check.evidence_ref && <> · 증빙 {check.evidence_ref}</>}
      </li>)}</ul>
      <p>검토 원천 {proposal.source_digest}</p>
      {ready && <>
        <label><input type="checkbox" checked={confirmed} disabled={busy}
          onChange={event => setConfirmed(event.target.checked)} /> 검사 결과와 원천을 확인했습니다.</label>
        <button type="button" disabled={busy || !confirmed} onClick={() => submit(proposal.source_digest)}>
          검토한 원천으로 마감 승인 요청
        </button>
      </>}
    </>}
  </div>;
}
