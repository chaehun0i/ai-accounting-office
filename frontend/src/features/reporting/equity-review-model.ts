// 자본변동표의 검토 상태와 권한에 따라 화면에서 요청할 수 있는 작업을 결정한다.
export function equityReviewActions(status: string, stale: boolean, permissions: string[]): string[] {
  if (stale) return [];
  if (["NOT_REQUESTED", "REJECTED"].includes(status) && permissions.includes("financial_statement.generate")) return ["request-review"];
  if (status === "REVIEW_REQUESTED" && permissions.includes("financial_statement.approve")) return ["approve", "reject"];
  return [];
}
