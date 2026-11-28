export type SubmissionReadiness = {
  run_id: string | null;
  run_status: string | null;
  period_status: string;
  stale: boolean;
  blocker_count: number;
};

export function canSubmitReviewedClosing(proposal: SubmissionReadiness, selectedRunId: string): boolean {
  return proposal.run_id === selectedRunId && proposal.run_status === "ACTIVE"
    && proposal.period_status === "CLOSING" && !proposal.stale && proposal.blocker_count === 0;
}
