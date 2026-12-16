// 기존 구성원의 역할 변경·접근 회수와 미수락 초대 취소를 구분한다.
"use client";

import { useEffect, useState, type FormEvent } from "react";
import { useAuth } from "@/features/auth/auth-provider";
import { authenticatedRequest } from "@/features/auth/session";
import { ApiError } from "@/shared/api";
import type { Company } from "../selection-state";

type Member = {
  id: string; user_id: string; version: number; email: string; role_code: string; status: "ACTIVE" | "REVOKED";
  user_status: string; permissions: string[];
};
type Invitation = { id: string; email: string; role_code: string; expires_at: string };
type Change = {
  id: string; user_id: string; actor_id: string; expected_version: number;
  action: "REQUESTED" | "CHANGED" | "REVOKED" | "APPROVED";
  before_role: string; after_role: string | null; request_event_id: string | null;
  reason: string; created_at: string;
};
type Team = { members: Member[]; invitations: Invitation[]; changes: Change[] };
type Revision = { key: string } & (
  { kind: "member"; member: Member } | { kind: "approval"; change: Change }
);
const roles = ["ACCOUNTANT", "REVIEWER", "TAX_ACCOUNTANT", "TAX_REVIEWER", "VIEWER", "AUDITOR"];
const actionLabels = {
  REQUESTED: "권한 확대 요청", CHANGED: "역할 변경", REVOKED: "접근 회수", APPROVED: "독립 승인·적용",
};

export function CompanyTeam({ company }: { company: Company }) {
  const actor = useAuth().user?.id;
  const [revision, setRevision] = useState<Revision | null>(null);
  const [team, setTeam] = useState<Team | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [pending, setPending] = useState<Invitation | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const base = `/companies/${company.id}`;

  useEffect(() => {
    const controller = new AbortController();
    const options = { signal: controller.signal };
    Promise.all([
      authenticatedRequest<Member[]>(`${base}/members`, options),
      authenticatedRequest<Invitation[]>(`${base}/invitations`, options),
      authenticatedRequest<Change[]>(`${base}/membership-changes`, options),
    ]).then(([members, invitations, changes]) => {
      if (!controller.signal.aborted) setTeam({ members, invitations, changes });
    }).catch((cause: unknown) => {
      if (!controller.signal.aborted) {
        setError(cause instanceof Error ? cause.message : "팀 정보를 불러오지 못했습니다.");
      }
    });
    return () => controller.abort();
  }, [base, attempt]);

  async function cancelInvitation(invitation: Invitation) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await authenticatedRequest(`${base}/invitations/${invitation.id}`, { method: "DELETE" });
      setTeam(current => current && ({
        ...current, invitations: current.invitations.filter(row => row.id !== invitation.id),
      }));
      setNotice("초대를 취소했습니다.");
    } catch (cause) {
      if (cause instanceof ApiError && [401, 403, 404].includes(cause.status)) setTeam(null);
      setError(cause instanceof Error ? cause.message : "초대를 취소하지 못했습니다.");
    } finally {
      setPending(null);
      setBusy(false);
    }
  }

  async function save(event: FormEvent<HTMLFormElement>, command: Revision) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const reason = String(form.get("reason") ?? "").trim();
    if (!reason) { setError("변경 사유를 입력해 주세요."); return; }
    const path = command.kind === "member"
      ? `${base}/members/${command.member.user_id}`
      : `${base}/membership-changes/${command.change.id}/approve`;
    const role = form.get("role");
    const payload = command.kind === "member"
      ? { reason, expected_version: command.member.version, role_code: role === "REVOKE" ? null : role }
      : { reason };
    setBusy(true); setError(""); setNotice("");
    try {
      const change = await authenticatedRequest<Change>(path, {
        method: command.kind === "member" ? "PATCH" : "POST",
        headers: { "Idempotency-Key": command.key },
        body: JSON.stringify(payload),
      });
      setNotice(change.action === "REQUESTED" ? "독립 승인 요청을 등록했습니다." : "변경을 적용했습니다.");
      setRevision(null);
      setTeam(null);
      setAttempt(value => value + 1);
    } catch (cause) {
      if (cause instanceof ApiError && [401, 403, 404, 409].includes(cause.status)) {
        setRevision(null);
        setTeam(null);
        setAttempt(value => value + 1);
      }
      setError(cause instanceof Error ? cause.message : "변경을 처리하지 못했습니다.");
    } finally { setBusy(false); }
  }

  const memberByUser = new Map(team?.members.map(member => [member.user_id, member]));
  const resolved = new Set(team?.changes.map(change => change.request_event_id));
  return <section className="panel" aria-label="팀 접근 관리">
    <h2>팀 접근 관리</h2>
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    <button type="button" disabled={busy} onClick={() => {
      setTeam(null); setPending(null); setRevision(null); setError(""); setNotice(""); setAttempt(value => value + 1);
    }}>새로고침</button>
    {!team && !error && <p role="status">팀 정보를 불러오는 중입니다.</p>}
    {team && <>
      <h3>구성원</h3>
      <table>
        <thead><tr><th scope="col">이메일</th><th scope="col">역할</th><th scope="col">상태</th><th scope="col">적용 권한</th><th scope="col">관리</th></tr></thead>
        <tbody>{team.members.map(member => <tr key={member.id}>
          <td>{member.email}</td><td>{member.role_code}</td>
          <td>{member.status === "REVOKED" ? "회수됨" : member.user_status === "ACTIVE" ? "활성" : "계정 비활성"}</td>
          <td>{member.permissions.length > 0 ? <details>
            <summary>권한 {member.permissions.length}개</summary>
            <ul>{member.permissions.map(permission => <li key={permission}>{permission}</li>)}</ul>
          </details> : "없음"}</td>
          <td>{member.status === "ACTIVE" && member.user_id !== actor && !["OWNER", "ADMIN"].includes(member.role_code) &&
            <button type="button" disabled={busy || !!revision} onClick={() => {
              setPending(null); setRevision({ kind: "member", member, key: crypto.randomUUID() });
            }}>역할 변경·회수</button>}</td>
        </tr>)}</tbody>
      </table>
      {revision && <form onSubmit={event => void save(event, revision)}>
        <fieldset disabled={busy}>
          <legend>{revision.kind === "member"
            ? `${revision.member.email} 접근 변경`
            : `${memberByUser.get(revision.change.user_id)?.email ?? revision.change.user_id} 권한 확대 승인`}</legend>
          {revision.kind === "member" ? <>
            <label>새 역할 또는 접근 회수<select name="role" required defaultValue="">
              <option value="" disabled>작업 선택</option>
              {roles.filter(role => role !== revision.member.role_code).map(role =>
                <option key={role} value={role}>{role}</option>)}
              <option value="REVOKE">회사 접근 회수</option>
            </select></label>
            <p>권한이 추가되는 변경은 다른 관리자의 승인 후 적용됩니다.</p>
          </> : <p>{revision.change.before_role} → {revision.change.after_role}</p>}
          <label>사유<input name="reason" required maxLength={500} /></label>
          <button type="submit">{revision.kind === "approval" ? "확인 후 승인" : "변경 확인"}</button>{" "}
          <button type="button" onClick={() => setRevision(null)}>돌아가기</button>
        </fieldset>
      </form>}
      <h3>변경 이력</h3>
      {team.changes.length === 0 ? <p>기록된 변경이 없습니다.</p> : <ul>
        {team.changes.map(change => {
          const member = memberByUser.get(change.user_id);
          const pending = change.action === "REQUESTED" && !resolved.has(change.id);
          const current = member?.status === "ACTIVE" && member.version === change.expected_version;
          return <li key={change.id}>
            {new Date(change.created_at).toLocaleString("ko-KR")} · {actionLabels[change.action]}
            {" · "}{member?.email ?? change.user_id} · {change.before_role} → {change.after_role ?? "회수"}
            {" · 처리자 "}{memberByUser.get(change.actor_id)?.email ?? change.actor_id}
            {" · "}{change.reason}
            {pending && (current ? " · 승인 대기" : " · 원천 변경됨")}
            {pending && current && actor !== change.actor_id && actor !== change.user_id &&
              <button type="button" disabled={busy || !!revision} onClick={() => {
                setPending(null); setRevision({ kind: "approval", change, key: crypto.randomUUID() });
              }}>승인 검토</button>}
          </li>;
        })}
      </ul>}
      <h3>수락 대기 초대</h3>
      {team.invitations.length === 0 ? <p>수락 대기 중인 초대가 없습니다.</p> : <ul>
        {team.invitations.map(invitation => <li key={invitation.id}>
          {invitation.email} · {invitation.role_code} · 만료 {new Date(invitation.expires_at).toLocaleDateString("ko-KR")}{" "}
          <button type="button" disabled={busy} onClick={() => { setRevision(null); setPending(invitation); }}>초대 취소</button>
        </li>)}
      </ul>}
      {pending && <div role="group" aria-label="초대 취소 확인">
        <p>{pending.email}에 보낸 초대를 취소하시겠습니까?</p>
        <button type="button" disabled={busy} onClick={() => void cancelInvitation(pending)}>취소 확정</button>{" "}
        <button type="button" disabled={busy} onClick={() => setPending(null)}>돌아가기</button>
      </div>}
    </>}
  </section>;
}
