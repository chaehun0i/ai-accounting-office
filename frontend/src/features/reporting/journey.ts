// 업무 화면을 이동할 때 선택한 기간과 전표 또는 승인 보고서의 식별자를 유지한다.
const uuid = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i;

export function periodLink(path: "/financial-statements" | "/reports" | "/closing", company: string, period: string) {
  return `${path}?${new URLSearchParams({ company, period })}`;
}

export function journalLink(id: string) {
  return `/journals#journal-${encodeURIComponent(id)}`;
}

export function approvedReportLink(company: string, period: string, snapshot: string, version: number, digest: string) {
  const query = new URLSearchParams({ company, period, snapshot, version: String(version), digest });
  return `/reports?${query}`;
}

export function readJourney(query: URLSearchParams, company: string) {
  const period = query.get("period");
  const scoped = query.has("company") || query.has("period");
  const pinned = ["snapshot", "version", "digest"].some(key => query.has(key));
  const snapshot = query.get("snapshot") ?? "";
  const version = Number(query.get("version"));
  const digest = query.get("digest") ?? "";
  const validPeriod = query.get("company") === company && period !== null && uuid.test(period);
  const target = pinned && validPeriod && uuid.test(snapshot)
    && Number.isSafeInteger(version) && version > 0 && /^[0-9a-f]{64}$/.test(digest)
    ? { approved_snapshot_id: snapshot, expected_version: version, expected_review_digest: digest }
    : null;
  return {
    period: validPeriod ? period : null,
    target,
    invalid: ((scoped || pinned) && !validPeriod) || (pinned && !target),
  };
}
