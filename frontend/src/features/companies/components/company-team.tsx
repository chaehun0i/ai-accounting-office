"use client";

import { useEffect, useState } from "react";
import { authenticatedRequest } from "@/features/auth/session";
import { ApiError } from "@/shared/api";
import type { Company } from "../selection-state";

type Member = {
  id: string; email: string; role_code: string; status: "ACTIVE" | "REVOKED";
  user_status: string; permissions: string[];
};
type Invitation = { id: string; email: string; role_code: string; expires_at: string };
type Team = { members: Member[]; invitations: Invitation[] };

export function CompanyTeam({ company }: { company: Company }) {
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
    ]).then(([members, invitations]) => {
      if (!controller.signal.aborted) setTeam({ members, invitations });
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

  return <section className="panel" aria-label="팀 접근 관리">
    <h2>팀 접근 관리</h2>
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    <button type="button" disabled={busy} onClick={() => {
      setTeam(null); setPending(null); setError(""); setNotice(""); setAttempt(value => value + 1);
    }}>새로고침</button>
    {!team && !error && <p role="status">팀 정보를 불러오는 중입니다.</p>}
    {team && <>
      <h3>구성원</h3>
      <table>
        <thead><tr><th scope="col">이메일</th><th scope="col">역할</th><th scope="col">상태</th><th scope="col">적용 권한</th></tr></thead>
        <tbody>{team.members.map(member => <tr key={member.id}>
          <td>{member.email}</td><td>{member.role_code}</td>
          <td>{member.status === "REVOKED" ? "회수됨" : member.user_status === "ACTIVE" ? "활성" : "계정 비활성"}</td>
          <td>{member.permissions.length > 0 ? <details>
            <summary>권한 {member.permissions.length}개</summary>
            <ul>{member.permissions.map(permission => <li key={permission}>{permission}</li>)}</ul>
          </details> : "없음"}</td>
        </tr>)}</tbody>
      </table>
      <h3>수락 대기 초대</h3>
      {team.invitations.length === 0 ? <p>수락 대기 중인 초대가 없습니다.</p> : <ul>
        {team.invitations.map(invitation => <li key={invitation.id}>
          {invitation.email} · {invitation.role_code} · 만료 {new Date(invitation.expires_at).toLocaleDateString("ko-KR")}{" "}
          <button type="button" disabled={busy} onClick={() => setPending(invitation)}>초대 취소</button>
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
