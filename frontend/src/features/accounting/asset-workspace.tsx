"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { authenticatedRequest } from "@/features/auth/session";
import type { Company } from "@/features/companies/selection-state";
import { journalLink, periodLink } from "@/features/reporting/journey";

type Period = { id: string; start_date: string; end_date: string };
type Account = { id: string; account_type: string; account_name: string; account_code: string; posting_allowed: boolean; status: string };
type Entry = { id: string; version: number; entry_date: string; description: string; journal_no: string;
  status: string; source_type: string; evidence_ids: string[]; lines: {account_id: string; debit_amount: string}[] };
type Policy = { version: number; effective_from: string; proration: string; acquisition_month: string };
type Report = {
  report_digest: string; period_version: number; digest: string; status: string; issues: string[];
  rows: {id: string; name: string; code: string; acquisition: string; cost: string; posted: string; carrying: string}[];
  differences: {account: string; expected: string; actual: string; difference: string}[];
  run: null | { policy_version: number; lines: {fixed_asset_id: string; current_depreciation: string; proposed_journal_id: string | null}[] };
};
const messages: Record<string,string> = {
  ASSET_SOURCE_REVERSED: "취득 전표의 역분개를 확인하세요.",
  ASSET_GL_MISMATCH: "전용 계정의 다른 분개와 누락된 취득 원천을 확인하세요.",
  DEPRECIATION_MISSING: "사용 중인 자산의 상각을 계산하세요.",
  DEPRECIATION_PENDING: "상각 전표의 승인·기표 상태를 확인하세요.",
};
const explain = (e:unknown) => e instanceof Error ? e.message : "고정자산 자료를 불러오지 못했습니다.";

export function AssetWorkspace({company}:{company:Company}) {
  const [periods,setPeriods]=useState<Period[]>([]);
  const [id,select]=useState("");
  const [error,fail]=useState("");
  useEffect(()=>{
    let active=true;
    authenticatedRequest<Period[]>("/accounting/periods",{headers:{"X-Company-ID":company.id}})
      .then(rows=>{if(active){
        setPeriods(rows);
        const query=new URLSearchParams(window.location.search);
        const requested=query.get("period");
        if(query.get("company")===company.id && requested && rows.some(row=>row.id===requested))select(requested);
      }}).catch(e=>{if(active)fail(explain(e))});
    return ()=>{active=false};
  },[company.id]);
  const period=periods.find(p=>p.id===id);
  return <section className="panel"><h1>고정자산대장</h1>
    <p>기표한 취득 전표 한 건을 자산 하나에 연결합니다. 정액법 상각은 독립 승인 후 전표를 기표해야 장부에 반영됩니다.</p>
    <label>회계기간<select value={id} onChange={e=>select(e.target.value)}>
      <option value="">기간 선택</option>{periods.map(p=><option key={p.id} value={p.id}>{p.start_date} ~ {p.end_date}</option>)}
    </select></label>
    {error && <p role="alert">{error}</p>}
    {period && <Register key={id} company={company} period={period}/>}
  </section>;
}

function Register({company,period}:{company:Company;period:Period}) {
  const [data,setData]=useState<{report:Report;accounts:Account[];entries:Entry[];policies:Policy[]}|null>(null);
  const [entryId,select]=useState("");
  const [revision,refresh]=useState(0);
  const [error,fail]=useState("");
  const [busy,saving]=useState(false);
  const retry=useRef<{key:string;intent:string}|null>(null);
  const manage=company.permissions.includes("asset.manage");
  useEffect(()=>{
    let active=true;
    const headers={"X-Company-ID":company.id};
    Promise.all([
      authenticatedRequest<Report>("/fixed-assets/reconciliation/"+period.id,{headers}),
      authenticatedRequest<Account[]>("/accounts",{headers}),
      manage ? authenticatedRequest<Entry[]>("/journals?date_from="+period.start_date+"&date_to="+period.end_date,{headers}) : [],
      authenticatedRequest<Policy[]>("/fixed-assets/policies",{headers}),
    ]).then(([report,accounts,entries,policies])=>{
      if(active)setData({report,accounts,entries,policies});
    }).catch(e=>{if(active)fail(explain(e))});
    return ()=>{active=false};
  },[company.id,manage,period,revision]);

  // 기간이나 회사가 바뀌면 진행 중인 파일 응답으로 다운로드를 시작하지 않는다.
  const mounted=useRef(false);
  useEffect(()=>{mounted.current=true;return ()=>{mounted.current=false}},[]);
  async function download(format:string,digest:string) {
    saving(true);fail("");
    try{
      const query=new URLSearchParams({format,expected_digest:digest});
      const file=await authenticatedRequest("/fixed-assets/reconciliation/"+period.id+"/download?"+query,
        {headers:{"X-Company-ID":company.id}},response=>response.blob());
      if(!mounted.current)return;
      const link=document.createElement("a");
      link.href=URL.createObjectURL(file);
      link.download="assets-"+period.end_date+"."+format.toLowerCase();
      link.click();
      window.setTimeout(()=>URL.revokeObjectURL(link.href),1000);
    }catch(e){fail(explain(e))}finally{saving(false)}
  }

  function reload(){fail("");select("");setData(null);refresh(v=>v+1)}
  async function submit(e:FormEvent<HTMLFormElement>,path:string,extra:object){
    e.preventDefault();
    const body=JSON.stringify({...Object.fromEntries(new FormData(e.currentTarget)),...extra});
    const intent=path+body;
    // 입력과 검토 원천이 같을 때만 이전 요청의 키를 재사용한다.
    const cmd=retry.current?.intent===intent?retry.current:{intent,key:crypto.randomUUID()};
    retry.current=cmd;
    saving(true);fail("");
    try{
      await authenticatedRequest(path,{method:"POST",body,headers:{"X-Company-ID":company.id,"Idempotency-Key":cmd.key}});
      retry.current=null;reload();
    }catch(e){fail(explain(e))}finally{saving(false)}
  }
  const notice=<>{error && <p role="alert">{error}</p>}<button disabled={busy} onClick={reload}>원천 다시 조회</button></>;
  if(!data)return error?notice:<p role="status">자산과 원장을 확인하고 있습니다.</p>;
  const {report,entries,accounts,policies}=data;
  const open=report.status==="OPEN";
  const entry=entries.find(j=>j.id===entryId);
  const options=(kind:string)=>accounts.filter(a=>a.status==="ACTIVE" && a.posting_allowed && a.account_type===kind)
    .map(a=><option key={a.id} value={a.id}>{a.account_code} · {a.account_name}</option>);
  return <>
    {notice}
    <h2>월말 대사 · {report.status}</h2>
    {report.issues.map(i=><p key={i} role="alert">{messages[i]??i}</p>)}
    {report.differences.map(d=><p key={d.account}>{accounts.find(a=>a.id===d.account)?.account_name??d.account} · 차변 기준 대장 {d.expected} / 원장 {d.actual} / 차이 {d.difference}</p>)}
    {!report.rows.length?<p>등록한 자산이 없습니다.</p>:<>
      {!report.issues.length && <p>자산 전용 계정 원장 대사 일치</p>}
      <table><thead><tr>{["자산 · 취득 전표","취득원가","당월 예정액","기표 누계","장부가액","상각 전표"].map(v=><th key={v}>{v}</th>)}</tr></thead>
      <tbody>{report.rows.map(a=>{
        const line=report.run?.lines.find(l=>l.fixed_asset_id===a.id);
        return <tr key={a.id}><td><Link href={journalLink(a.acquisition)}>{a.code} · {a.name}</Link></td>
          <td>{a.cost}</td><td>{line?.current_depreciation??"—"}</td><td>{a.posted}</td><td>{a.carrying}</td>
          <td>{line?.proposed_journal_id?<Link href={journalLink(line.proposed_journal_id)}>전표 확인</Link>:"—"}</td></tr>
      })}</tbody></table></>}
    <Link href={periodLink("/closing",company.id,period.id)}>월마감 검사</Link>
    {report.rows.length>0 && <section><h3>세무 검토용 자산대장·상각 명세</h3>
      <p>회계상 금액이며 세무상 인정액은 별도 검토가 필요합니다. 마감 및 대사 완료 후 내려받을 수 있습니다.</p>
      {company.permissions.includes("report.export") && ["XLSX","PDF","CSV"].map(format=>
        <button key={format} disabled={busy || report.status!=="CLOSED" || !!report.issues.length}
          onClick={()=>void download(format,report.report_digest)}>{format} 내려받기</button>)}
    </section>}
    <h2>정액법 정책</h2>
    {policies.map(p=><p key={p.version}>버전 {p.version} · {p.effective_from}부터 · {p.proration==="DAILY"?"일할":"월할"} · {p.acquisition_month==="FULL"?"개시월":"익월"}</p>)}
    {report.run && <p>이번 상각 적용 정책 버전 {report.run.policy_version}</p>}
    {manage && open && !report.run && <>
      <form onSubmit={e=>submit(e,"/fixed-assets/policies",{effective_from:period.start_date})}>
        <label>첫 달 계산<select required name="proration"><option value="">선택</option><option value="MONTHLY">월할</option><option value="DAILY">일할</option></select></label>
        <label>상각 시작<select required name="acquisition_month"><option value="">선택</option><option value="FULL">사용 개시월</option><option value="NEXT_MONTH">익월</option></select></label>
        <button disabled={busy}>선택한 월부터 정책 등록</button>
      </form>
      <h2>취득 전표 연결</h2>
      <label>기표 전표<select value={entryId} onChange={e=>select(e.target.value)}><option value="">전표 선택</option>
        {entries.filter(j=>j.status==="POSTED" && !["ASSET","REVERSAL"].includes(j.source_type) && !report.rows.some(a=>a.acquisition===j.id)).map(j=>
          <option key={j.id} value={j.id}>{j.entry_date} · {j.journal_no} · {j.description}</option>)}</select></label>
      {entry && <form key={entry.id} onSubmit={e=>submit(e,"/fixed-assets",{acquisition_date:entry.entry_date,acquisition_journal_id:entry.id,expected_version:entry.version})}>
        <p>증빙 {entry.evidence_ids.join(", ")||"연결 없음"} · <Link href={journalLink(entry.id)}>원전표 확인</Link></p>
        {entry.lines.map((l,i)=><p key={i}>{accounts.find(a=>a.id===l.account_id)?.account_name} 차변 {l.debit_amount}</p>)}
        <label>자산 코드<input required name="asset_code" pattern="[A-Z0-9][A-Z0-9_\-]{0,39}"/></label>
        <label>자산명<input required name="asset_name"/></label><label>분류<input required name="asset_class"/></label>
        <label>사용 개시일<input required type="date" min={entry.entry_date} name="in_service_date"/></label>
        <label>취득원가<input required inputMode="decimal" name="acquisition_cost"/></label>
        <label>잔존가치<input required inputMode="decimal" name="residual_value"/></label>
        <label>내용연수(개월)<input required type="number" min="1" max="1200" name="useful_life_months"/></label>
        <label>취득 계정<select required name="asset_account_id">{options("ASSET")}</select></label>
        <label>누계액 계정<select required name="accumulated_account_id">{options("ASSET")}</select></label>
        <label>상각비 계정<select required name="expense_account_id">{options("EXPENSE")}</select></label>
        <button disabled={busy}>자산 등록</button>
      </form>}
    </>}
    {company.permissions.includes("asset.depreciation.run") && open && !report.run && report.rows.length>0 &&
      <form onSubmit={e=>submit(e,"/depreciation-runs",{period_id:period.id,expected_version:report.period_version,expected_digest:report.digest})}>
        <p>실행 후 이번 달의 추가 등록은 제한됩니다. 취득 누락과 적용 정책을 먼저 확인하세요.</p>
        <button disabled={busy || !policies.some(p=>p.effective_from<=period.start_date)}>월말 상각 계산 및 전표 초안 생성</button>
      </form>}
  </>;
}
