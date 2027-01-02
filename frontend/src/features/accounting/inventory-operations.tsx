"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { authenticatedRequest } from "@/features/auth/session";
import type { Company } from "@/features/companies/selection-state";
import { journalLink } from "@/features/reporting/journey";
import { inventoryOperationBody } from "./inventory-operations-model";

type Master = {id:string; code:string; name:string};
type Journal = {id:string; journal_no:string; description:string; entry_date:string};
type Movement = {id:string; kind:string; item:string; day:string; quantity:string};
type Transfer = {
  id:string; occurred_on:string; item_id:string; from_warehouse_id:string; to_warehouse_id:string;
  quantity:string; status:string; version:number; amount:string|null; reason:string;
  layers:{quantity:string; amount:string; origin_id:string|null}[];
};
type Count = {
  id:string; occurred_on:string; item_id:string; status:string; version:number; book_quantity:string; book_amount:string;
  counted_quantity:string; variance:string; reason:string; evidence_id:string;
  journal_id:string|null;
};
type Props = {
  company:Company; start:string; end:string; open:boolean;
  items:Master[]; warehouses:Master[]; entries:Journal[]; movements:Movement[];
  expenses:{id:string; account_name:string}[]; reload:()=>void;
};

export function InventoryOperations(props:Props) {
  const {company,start,end,open,items,warehouses,entries,movements,expenses,reload}=props;
  const [transfers,setTransfers]=useState<Transfer[]>([]);
  const [counts,setCounts]=useState<Count[]>([]);
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const [revision,setRevision]=useState(0);
  const retry=useRef({command:"",key:""});
  const has=(code:string)=>company.permissions.includes(code);
  useEffect(()=>{
    const headers={"X-Company-ID":company.id};
    let active=true;
    Promise.all([
      authenticatedRequest<Transfer[]>("/inventory/transfers",{headers}),
      authenticatedRequest<Count[]>("/inventory-counts",{headers}),
    ]).then(([stockTransfers,stockCounts])=>{
      if(active){setTransfers(stockTransfers);setCounts(stockCounts);}
    }).catch(cause=>{if(active)setError(cause instanceof Error?cause.message:"재고 이력을 조회하지 못했습니다.");});
    return ()=>{active=false;};
  },[company.id,revision]);
  async function submit(event:FormEvent<HTMLFormElement>,path:string) {
    event.preventDefault();
    if(busy)return;
    const body=inventoryOperationBody(new FormData(event.currentTarget));
    if(retry.current.command!==path+body)retry.current={command:path+body,key:crypto.randomUUID()};
    setBusy(true);
    setError("");
    try {
      await authenticatedRequest(path,{method:"POST",body,headers:{
        "X-Company-ID":company.id,"Idempotency-Key":retry.current.key,
      }});
      retry.current={command:"",key:""};
      setRevision(value=>value+1);
      reload();
    } catch(cause) {
      setError(cause instanceof Error?cause.message:"재고 업무를 저장하지 못했습니다.");
    } finally {
      setBusy(false);
    }
  }
  const itemOptions=items.map(v=><option key={v.id} value={v.id}>{v.name}</option>);
  const warehouseOptions=warehouses.map(v=><option key={v.id} value={v.id}>{v.name}</option>);
  const inPeriod=(day:string)=>start<=day&&day<=end;
  return <section>
    <h3>창고 이동·실사·반품</h3>
    {error&&<p role="alert">{error}</p>}
    {open&&has("inventory.uom.approve")&&<details><summary>단위 환산 승인</summary>
      <form onSubmit={e=>void submit(e,"/inventory/uom-conversions")}>
        <label>품목<select name="item_id" required>{itemOptions}</select></label>
        <label>입력 단위<input name="from_unit" required maxLength={20}/></label>
        <label>입력 단위 하나당 기준 수량<input name="factor" inputMode="decimal" required/></label>
        <label>효력 시작일<input name="effective_from" type="date" required defaultValue={start}/></label>
        <label>효력 종료일<input name="effective_to" type="date"/></label>
        <button disabled={busy}>환산 등록</button>
      </form>
    </details>}
    {open&&has("inventory.manage")&&<details><summary>창고 이동 요청</summary>
      <form onSubmit={e=>void submit(e,"/inventory/transfers")}>
        <label>품목<select name="item_id" required>{itemOptions}</select></label>
        <label>출발 창고<select name="from_warehouse_id" required>{warehouseOptions}</select></label>
        <label>도착 창고<select name="to_warehouse_id" required>{warehouseOptions}</select></label>
        <label>이동일<input name="occurred_on" type="date" min={start} max={end} required defaultValue={start}/></label>
        <label>수량<input name="input_quantity" required inputMode="decimal"/></label>
        <label>기준 단위 또는 승인 단위<input name="input_unit" required maxLength={20}/></label>
        <label>증빙 ID<input name="evidence_id"/></label>
        <label>사유<input name="reason" required maxLength={500}/></label>
        <button disabled={busy}>이동 검토 요청</button>
      </form>
    </details>}
    {transfers.filter(v=>inPeriod(v.occurred_on)).map(v=><div key={v.id}>
      <p>{v.occurred_on} · {items.find(x=>x.id===v.item_id)?.name ?? v.item_id} · {warehouses.find(x=>x.id===v.from_warehouse_id)?.name ?? v.from_warehouse_id} → {warehouses.find(x=>x.id===v.to_warehouse_id)?.name ?? v.to_warehouse_id} · {v.quantity} · {v.status} · {v.amount ?? "승인 전"} · {v.reason}</p>
      {v.layers.length>0&&<ul>{v.layers.map((p,i)=><li key={i}>{p.quantity} / {p.amount}원 · {p.origin_id??"이동평균"}</li>)}</ul>}
      {open&&has("inventory.transfer.approve")&&v.status==="REVIEW_REQUIRED"&&
        <form onSubmit={e=>void submit(e,`/inventory/transfers/${v.id}/approve`)}>
          <input type="hidden" name="expected_version" value={v.version}/><button disabled={busy}>이동 승인</button>
        </form>}
    </div>)}
    {open&&has("inventory.count")&&<details><summary>실사·폐기·감모 기록</summary>
      <form onSubmit={e=>void submit(e,"/inventory-counts")}>
        <label>품목<select name="item_id" required>{itemOptions}</select></label>
        <label>창고<select name="warehouse_id" required>{warehouseOptions}</select></label>
        <label>유형<select name="kind"><option value="COUNT">실사</option><option value="SCRAP">폐기</option><option value="SHRINKAGE">감모</option></select></label>
        <label>기준일<input name="occurred_on" type="date" min={start} max={end} required defaultValue={start}/></label>
        <label>확인한 실제 수량<input name="counted_quantity" required inputMode="decimal"/></label>
        <label>증빙 ID<input name="evidence_id" required/></label>
        <label>사유<input name="reason" required maxLength={500}/></label>
        <button disabled={busy}>실사 검토 요청</button>
      </form>
    </details>}
    {counts.filter(v=>inPeriod(v.occurred_on)).map(v=><div key={v.id}>
      <p>{v.occurred_on} · {items.find(x=>x.id===v.item_id)?.name ?? v.item_id} · 장부 {v.book_quantity} ({v.book_amount}원) / 실재 {v.counted_quantity} / 차이 {v.variance} · {v.status==="COST_BASIS_REQUIRED"?"증가분 원가 정책 확인 필요":v.status} · {v.reason}</p>
      <p>증빙 {v.evidence_id}{v.journal_id&&<> · <Link href={journalLink(v.journal_id)}>조정 전표 승인·기표</Link></>}</p>
      {open&&has("inventory.adjust")&&v.status==="REVIEW_REQUIRED"&&
        <form onSubmit={e=>void submit(e,`/inventory-counts/${v.id}/approve`)}>
          <input type="hidden" name="expected_version" value={v.version}/>
          {!/^0(?:\.0+)?$/.test(v.variance)&&<label>재고손실 계정<select name="expense_account_id" required>
            <option value="">계정 선택</option>{expenses.map(x=><option key={x.id} value={x.id}>{x.account_name}</option>)}
          </select></label>}
          <button disabled={busy}>차이 검토 확인</button>
        </form>}
    </div>)}
    {open&&has("inventory.manage")&&<details><summary>전량 반품 연결</summary>
      <form onSubmit={e=>void submit(e,"/inventory/returns")}>
        <label>원입고·출고 ID<input name="original_move_id" list="inventory-return-origins" required/></label>
        <datalist id="inventory-return-origins">{movements.filter(m=>["RECEIPT","ISSUE"].includes(m.kind)).map(m=>
          <option key={m.id} value={m.id}>{m.day} · {m.item} · {m.quantity}</option>)}</datalist>
        <label>적용된 Credit Note ID<input name="note_id" required/></label>
        <label>정정 문서 버전<input name="expected_version" type="number" min="1" required/></label>
        <label>기표 정정 전표<select name="source_id" required><option value="">전표 선택</option>
          {entries.map(j=><option key={j.id} value={j.id}>{j.entry_date} · {j.journal_no} · {j.description}</option>)}
        </select></label>
        <button disabled={busy}>반품 연결</button>
      </form>
    </details>}
  </section>;
}
