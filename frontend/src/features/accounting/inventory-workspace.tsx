"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { authenticatedRequest } from "@/features/auth/session";
import type { Company } from "@/features/companies/selection-state";
import { InventoryOperations } from "./inventory-operations";
import { journalLink, periodLink } from "@/features/reporting/journey";

type Period = { id:string; start_date:string; end_date:string; status:string };
type Master = { id:string; code:string; name:string; method?:string; unit?:string };
type Account = { id:string; account_name:string; account_type:string; status:string; posting_allowed:boolean };
type Entry = { id:string; version:number; entry_date:string; journal_no:string; description:string; status:string; source_type:string };
type Report = {
  digest:string; issues:string[];
  layers: {item:string;warehouse:string;layer:number;quantity:string;amount:string}[];
  balances: { name:string; item:string; warehouse:string; method:string; unit:string; opening:string; opening_amount:string; received:string; received_amount:string; issued:string; issued_amount:string; closing:string; closing_amount:string }[];
  rows: { id:string; item:string; warehouse:string; day:string; kind:string; quantity:string; amount:string; status:string; journal:string|null; source:string|null; evidence:string[]; transaction:string|null }[];
  transfers?: {id:string; day:string; quantity:string; status:string; reason:string}[];
  counts?: {id:string; day:string; variance:string; status:string; reason:string}[];
  checks: {account:string; amount:string; gl:string; difference:string}[];
};
const explain = (e:unknown) => e instanceof Error ? e.message : "재고 원천과 권한을 확인하세요.";

export function InventoryWorkspace({company,agent=false}:{company:Company;agent?:boolean}) {
  const [periods,setPeriods]=useState<Period[]>([]);
  const [error,fail]=useState("");
  const [id,select]=useState("");
  useEffect(()=>{
    let active=true;
    authenticatedRequest<Period[]>("/accounting/periods",{headers:{"X-Company-ID":company.id}})
      .then(rows=>{if(active)setPeriods(rows);}).catch(e=>{if(active)fail(explain(e));});
    return ()=>{active=false;};
  },[company.id]);
  const period=periods.find(p=>p.id===id);
  return <section className="panel"><h2>{agent?"재고 잔액·대사 조회":"재고 수불부"}</h2>
    <p>독립 승인된 창고 이동과 기표된 재고 전표를 잔액에 반영합니다. 출고 초안은 독립 승인·기표 전까지 같은 품목과 창고의 다음 수불을 보류합니다.</p>
    <label>회계기간<select value={id} onChange={e=>select(e.target.value)}>
      <option value="">기간 선택</option>{periods.map(p=><option key={p.id} value={p.id}>{p.start_date} ~ {p.end_date} · {p.status}</option>)}
    </select></label>
    {error && <p role="alert">{error}</p>}
    {period && <Ledger key={company.id+id} company={company} period={period} agent={agent}/>}
  </section>;
}

function Ledger({company,period,agent}:{company:Company;period:Period;agent:boolean}) {
  const [state,set]=useState<{report:Report; items:Master[]; warehouses:Master[]; accounts:Account[]; entries:Entry[]}>();
  const [error,fail]=useState("");
  const [notice,inform]=useState("");
  const [busy,block]=useState(false);
  const [revision,refresh]=useState(0);
  const mounted=useRef(true);
  const retry=useRef({request:"",key:""});
  const canWrite=!agent && period.status==="OPEN" && company.permissions.includes("inventory.manage");
  const query=new URLSearchParams({start:period.start_date,end:period.end_date}).toString();
  useEffect(()=>{
    mounted.current=true;
    let active=true;
    const headers={"X-Company-ID":company.id};
    Promise.all([
      agent?authenticatedRequest<{data:Report}>("/agent/queries/inventory?"+query,{headers}).then(r=>r.data)
        :authenticatedRequest<Report>("/inventory/valuation?"+query,{headers}),
      !agent?authenticatedRequest<Master[]>("/inventory/items",{headers}):[],
      !agent?authenticatedRequest<Master[]>("/warehouses",{headers}):[],
      (canWrite || (!agent && company.permissions.includes("inventory.adjust")))?authenticatedRequest<Account[]>("/accounts",{headers}):[],
      canWrite?authenticatedRequest<Entry[]>("/journals?date_from="+period.start_date+"&date_to="+period.end_date,{headers}):[],
    ]).then(([report,items,warehouses,accounts,entries])=>{
      if(active)set({report,items,warehouses,accounts,entries});
    }).catch(e=>{if(active)fail(explain(e));});
    return ()=>{active=false;mounted.current=false;};
  },[company.id,agent,canWrite,query,period,revision]);
  function reload(){set(undefined);fail("");refresh(n=>n+1);}
  async function save(event:FormEvent<HTMLFormElement>,path:string){
    event.preventDefault();
    if(busy)return;
    const values=Object.fromEntries(new FormData(event.currentTarget));
    const entry=state?.entries.find(e=>e.id===values.source_id);
    const body=JSON.stringify({...values,expected_version:entry?.version});
    if(retry.current.request!==path+body)retry.current={request:path+body,key:crypto.randomUUID()};
    block(true);fail("");inform("");
    try{
      await authenticatedRequest(path,{method:"POST",headers:{"X-Company-ID":company.id,"Idempotency-Key":retry.current.key},body});
      retry.current={request:"",key:""};
      inform(values.kind==="ISSUE"?"출고 초안을 만들었습니다. 아래 전표에서 승인·기표를 진행하세요.":"등록했습니다.");
      reload();
    }catch(e){fail(explain(e));}finally{block(false);}
  }
  async function download(format:string){
    if(!state)return;
    block(true);fail("");
    try{
      const file=await authenticatedRequest("/inventory/valuation/download?"+query+"&format="+format+"&expected_digest="+state.report.digest,{headers:{"X-Company-ID":company.id}},response=>response.blob());
      if(!mounted.current)return;
      const link=document.createElement("a");
      link.href=URL.createObjectURL(file);link.download="inventory-"+period.end_date+"."+format.toLowerCase();
      link.click(); URL.revokeObjectURL(link.href);
    }catch(e){fail(explain(e));}finally{block(false);}
  }
  const report=state?.report;
  return <>
    {error && <p role="alert">{error}</p>}{notice && <p role="status">{notice}</p>}
    <button disabled={busy} onClick={reload}>다시 조회</button>
    {!state && !error && <p>전표와 재고를 대사하고 있습니다.</p>}
    {state && canWrite && <fieldset disabled={busy}><legend>수불 등록</legend>
      <details><summary>창고·품목 등록</summary>
        <form onSubmit={e=>void save(e,"/warehouses")}>
          <label>창고 코드<input required name="code" pattern="[A-Z0-9_\-]+"/></label><label>창고명<input required name="name"/></label><button>창고 등록</button>
        </form>
        <form onSubmit={e=>void save(e,"/inventory/items")}>
          <label>품목 코드<input required name="code"/></label><label>품목명<input required name="name"/></label>
          <label>수량 단위<input required name="unit"/></label>
          <label>평가법<select required name="method"><option value="">등록 후 변경 불가</option><option value="FIFO">선입선출</option><option value="MOVING_WEIGHTED_AVERAGE">이동평균</option></select></label>
          {["ASSET","EXPENSE"].map(type=><label key={type}>{type==="ASSET"?"재고자산 전용 계정":"매출원가 계정"}
            <select required name={type==="ASSET"?"inventory_account_id":"cost_account_id"}><option value="">계정 선택</option>
              {state.accounts.filter(a=>a.account_type===type && a.posting_allowed && a.status==="ACTIVE").map(a=><option key={a.id} value={a.id}>{a.account_name}</option>)}
            </select></label>)}
          <button>품목 등록</button>
        </form>
      </details>
      <p>한 전표를 한 품목에만 연결합니다. 입고는 재고 차변, 출고는 매출원가가 없는 매출 전표를 선택하세요.</p>
      <form onSubmit={e=>void save(e,"/inventory/movements")}>
        <label>창고<select name="warehouse_id" required><option value="">창고 선택</option>{state.warehouses.map(v=><option key={v.id} value={v.id}>{v.name}</option>)}</select></label>
        <label>품목<select name="item_id" required><option value="">품목 선택</option>{state.items.map(v=><option key={v.id} value={v.id}>{v.name} · {v.unit} · {v.method}</option>)}</select></label>
        <label>수불 유형<select name="kind"><option value="RECEIPT">입고 확정</option><option value="ISSUE">출고 제안</option></select></label>
        <label>원전표<select required name="source_id"><option value="">기표 전표 선택</option>
          {state.entries.filter(e=>e.status==="POSTED" && ["MANUAL","TRANSACTION","OPENING"].includes(e.source_type)).map(e=><option key={e.id} value={e.id}>{e.entry_date} · {e.journal_no} · {e.description}</option>)}</select></label>
        <label>수량<input name="quantity" required inputMode="decimal"/></label><button>수불 등록</button>
      </form>
    </fieldset>}
    {!agent&&state&&<InventoryOperations key={company.id} company={company} start={period.start_date} end={period.end_date}
      open={period.status==="OPEN"} items={state.items} warehouses={state.warehouses} entries={state.entries}
      movements={state.report.rows} expenses={state.accounts.filter(a=>a.account_type==="EXPENSE" && a.status==="ACTIVE" && a.posting_allowed)} reload={reload}/>}
    {report && <>
      {agent&&report.transfers?.map(v=><p key={v.id}>{v.day} 창고 이동 · {v.quantity} · {v.status} · {v.reason}</p>)}
      {agent&&report.counts?.map(v=><p key={v.id}>{v.day} 실사 · 차이 {v.variance} · {v.status} · {v.reason}</p>)}
      <h3>수량 / 평가금액</h3>
      {!report.balances.length && <p>기준일까지 등록된 수불이 없습니다.</p>}
      {report.issues.map(code=><p role="alert" key={code}>{code} · 연결 전표와 원장 차이를 확인하세요.</p>)}
      <table><thead><tr>{["품목·창고","기초","입고","출고","기말"].map(s=><th key={s}>{s}</th>)}</tr></thead><tbody>
        {report.balances.map(b=><tr key={b.item+":"+b.warehouse}><th>{b.name} ({b.item}) · {b.warehouse} · {b.unit} · {b.method}</th>
        <td>{b.opening} / {b.opening_amount}</td><td>{b.received} / {b.received_amount}</td><td>{b.issued} / {b.issued_amount}</td><td>{b.closing} / {b.closing_amount}</td></tr>)}
      </tbody></table>
      {report.layers.length>0 && <details><summary>기말 원가층과 단가 근거</summary>
        <p>각 층의 평가금액과 잔여 수량을 함께 표시합니다. 선입선출은 앞선 층부터 사용합니다.</p>
        {report.layers.map(layer=><p key={[layer.item,layer.warehouse,layer.layer].join(":")}>{layer.item} · {layer.warehouse} · {layer.layer}층 · {layer.amount}원 / {layer.quantity}단위</p>)}
      </details>}
      {report.checks.map(row=><p key={row.account}>{row.account} · 수불부 {row.amount} / 원장 {row.gl} / 차이 {row.difference}</p>)}
      <h3>입출고 및 기표 근거</h3>
      {report.rows.map(r=><p key={r.id}>{r.day} · {r.item} · {r.warehouse} · {({ISSUE:"출고",RECEIPT:"입고",TRANSFER_OUT:"이동 출고",TRANSFER_IN:"이동 입고",COUNT_LOSS:"실사 감소",SCRAP:"폐기",SHRINKAGE:"감모",PURCHASE_RETURN:"매입반품",SALES_RETURN:"매출반품"} as Record<string,string>)[r.kind]??r.kind} {r.quantity} / {r.amount} · {r.source&&<Link href={journalLink(r.source)}>원거래</Link>} · {r.journal?<Link href={journalLink(r.journal)}>전표 {r.status}</Link>:r.status} · 증빙 {r.evidence.join(", ")||"연결 없음"}</p>)}
      {agent?<Link href="/inventory">재고 수불부로 이동</Link>:company.permissions.includes("report.export") && ["XLSX","CSV","PDF"].map(fmt=><button key={fmt} disabled={busy || !report.rows.length && !report.checks.length} onClick={()=>void download(fmt)}>{fmt} 내려받기</button>)}
      <p><Link href={periodLink("/closing",company.id,period.id)}>월마감 검토</Link> · 원천 {report.digest}</p>
    </>}
  </>;
}
