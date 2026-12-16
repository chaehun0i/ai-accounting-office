// 화면에서 검토한 검사 결과로 마감 승인 요청을 보낼 수 있는지 판단한다.
export type SubmissionReadiness = {
  run_id: string | null;
  run_status: string | null;
  period_status: string;
  stale: boolean;
  blocker_count: number;
};

export function canSubmitReviewedClosing(proposal: SubmissionReadiness, selectedRunId: string): boolean {
  // 다른 실행에서 차단 항목을 해소해도 사용자가 검토한 실행의 승인을 대신할 수 없다.
  return proposal.run_id === selectedRunId && proposal.run_status === "ACTIVE"
    && proposal.period_status === "CLOSING" && !proposal.stale && proposal.blocker_count === 0;
}
