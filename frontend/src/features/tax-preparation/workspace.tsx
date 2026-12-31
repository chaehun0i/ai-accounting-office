"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { authenticatedRequest } from "@/features/auth/session";
import type { Company } from "@/features/companies/selection-state";
import { ApiError } from "@/shared/api";
import { FactForm, SetupForms, type Candidate } from "./source-forms";

type TaxPeriod = { id: string; tax_type: "VAT" | "WITHHOLDING" | "INCOME" | "CORPORATE"; period_start: string; period_end: string };
type Check = { guidance: string; code: string; severity: string; source_id: string | null };
import { packageAccessProblem, paymentValue, canReadSettlement, checkOrigin, requestProblem, scopeLabel, reviewRows, type Fact } from "./facts";
type PaymentProof = {
  reversal_date?: string | null; reversal_ids?: string[];
  applications?: [string, string, string][];
  fact_id: string; kind: "AR" | "AP"; status: string; counterparty_id: string | null;
  origin_id: string | null; origin_date: string | null; origin_amount: string | null;
  settlement_id: string | null; settlement_date: string | null; payment_amount: string | null;
  allocated: string | null; outstanding: string | null; unapplied: string | null;
  origin_journal_id: string | null; payment_journal_id: string | null;
  evidence_ids: string[]; origin_evidence_ids: string[]; issues: string[];
};
type Preparation = {
  reconciliation_visible: boolean;
  sheets: {title:string; columns:string[]; rows:string[][]}[];
  details_visible:boolean;
  payment_details_allowed: boolean; payment_proofs: PaymentProof[];
  candidates: Candidate[];
  source_digest: string; status: string; package_source_valid: boolean; checks: Check[]; vat_items: Fact[]; withholding_items: Fact[];
  sales_supply: string; purchase_supply: string; purchase_tax: string; output_tax: string; deductible_input_tax: string; net_payments: string; withholding_tax: string; local_tax: string;
};
type TaxEvent = { includes_inventory: boolean; includes_reconciliation: boolean; download_count: number; last_download_at: string | null; includes_assets: boolean; includes_settlements: boolean; id: string; actor_id: string; source_digest: string; created_at: string; format: string | null; file_sha256: string | null };
type Preview = { data: { coverage: string[]; source_digest: string; checks: Check[]; next_path: string; status: string } };
type Format = "CSV" | "PDF" | "XLSX";

const explain = (error: unknown) => error instanceof ApiError ? error.message : "세무 검토자료를 처리하지 못했습니다.";

type Trace = { id: string; actor_id: string; tool_code: string; source_digest: string; created_at: string; package_id: string | null };

// 세무기간과 회계기간의 식별자는 다르므로 서버에서 확인한 회사별 월만 연결한다.
function AssetLinks({company,period}:{company:string;period:string}){
  const [months,setMonths]=useState<{id:string;end_date:string;status:string}[]|null>(null);
  const [error,fail]=useState("");
  useEffect(()=>{
    let active=true;
    authenticatedRequest<{id:string;end_date:string;status:string}[]>("/tax/periods/"+period+"/asset-periods",
      {headers:{"X-Company-ID":company}}).then(rows=>{if(active)setMonths(rows)})
      .catch(e=>{if(active)fail(explain(e))});
    return ()=>{active=false};
  },[company,period]);
  return <details><summary>고정자산 부속자료 확인</summary>
    <p>기간에 포함된 한 달 전체를 기준으로 조회합니다. 세액과 기존 패키지에는 자동 합산하지 않습니다.</p>
    {error && <p role="alert">{error}</p>}
    {!months && !error && <p>월별 원천 확인 중…</p>}
    {months?.length===0 && <p>연결할 회계기간이 없습니다.</p>}
    {months?.map(row=><p key={row.id}><Link href={"/fixed-assets?"+new URLSearchParams({company,period:row.id})}>
      {row.end_date} · {row.status==="CLOSED"?"대사 및 명세 확인":"마감 전 원천 확인"}</Link></p>)}
  </details>;
}

function PreparationPanel({ company, period, agent, previewDigest }: {
  company: Company; period: TaxPeriod; agent: boolean; previewDigest?: string;
}) {
  const companyId = company.id;
  const book = period.tax_type === "INCOME" || period.tax_type === "CORPORATE";
  const canReview = company.permissions.includes("tax.treatment.approve");
  const [traces, setTraces] = useState<Trace[]>([]);
  const [source, setSource] = useState<Preparation | null>(null);
  const [history, setHistory] = useState<TaxEvent[]>([]);
  const [format, setFormat] = useState<Format>("XLSX");
  const [error, setError] = useState("");
  const [revision, refresh] = useState(0);
  const [busy, setBusy] = useState(false);
  const retry = useRef<{ body: string; key: string } | null>(null);
  const path = "/tax/periods/" + period.id + "/preparation";
  useEffect(() => {
    let active = true;
    const headers = { "X-Company-ID": companyId };
    Promise.all([
      authenticatedRequest<Preparation>(path, { headers }),
      authenticatedRequest<TaxEvent[]>(path + "/events", { headers }),
      authenticatedRequest<Trace[]>(path + "/traces", { headers }),
    ]).then(([source, events, traces]) => {
      if (active) { setSource(source); setHistory(events); setTraces(traces); }
    }).catch(error => { if (active) setError(explain(error)); });
    return () => { active = false; };
  }, [companyId, path, revision]);

  // 파일 생성 이력과 사람의 검토 기록을 구분한다. 원천이 달라지면 이전 검토는 유효하지 않다.
  const reviewed = history.some(event => !event.format && event.source_digest === source?.source_digest);
  // 인공지능이 미리 확인한 자료와 현재 원천이 다르면 다시 검증한 후에만 생성한다.
  const stale = agent && source && previewDigest !== source.source_digest;
  const accessProblem = source && packageAccessProblem(book, source, company.permissions);
  const packageBlocked = !!accessProblem || !source?.package_source_valid || !!stale;

  async function record(format: Format | null) {
    if (!source || busy) return;
    setBusy(true);
    setError("");
    const agentPackage = agent && format !== null;
    const body = JSON.stringify({
      expected_digest: source.source_digest, format,
      ...(agentPackage ? { period_id: period.id, confirmed: true } : {}),
    });
    const command = retry.current?.body === body ? retry.current : { body, key: crypto.randomUUID() };
    retry.current = command;
    try {
      await authenticatedRequest(agentPackage ? "/agent/actions/tax-preparation-package" : path + "/events", {
        method: "POST", body,
        headers: { "X-Company-ID": companyId, "Idempotency-Key": command.key },
      });
      retry.current = null;
    } catch (error) {
      setError(explain(error));
    } finally {
      setSource(null);
      refresh(value => value + 1);
      setBusy(false);
    }
  }

  async function download(event: TaxEvent) {
    setError("");
    try {
      const blob = await authenticatedRequest(
        "/tax/preparation/packages/" + event.id + "/download",
        { headers: { "X-Company-ID": companyId } }, response => response.blob(),
      );
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = "tax_review_" + event.id + "." + event.format?.toLowerCase();
      link.click();
      refresh(value => value + 1);
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {
      setError(explain(error));
    }
  }

  return <section>
    <button type="button" disabled={busy} onClick={() => {
      setError(""); setSource(null); refresh(value => value + 1);
    }}>원천 재검증</button>
    {error && <p role="alert">{error}</p>}
    {!source && !error && <p role="status">세무 원천을 확인하고 있습니다…</p>}
    {source && <>
      {!agent && ["asset.read","ledger.read","period.read"].every(code=>company.permissions.includes(code)) &&
        <AssetLinks key={companyId+period.id} company={companyId} period={period.id}/>}
      <p>{source.status} · 원천 digest <code>{source.source_digest}</code></p>
      {book ? <p>장부 기준 임시 검토자료입니다. 수익·비용은 기간 합계, 잔액은 기말 기준입니다. 과세소득이나 세액은 산출하지 않습니다.</p> : <>
      <p>{scopeLabel(source.vat_items.length + source.withholding_items.length, period.tax_type === "VAT")}</p>
      {source.status !== "NOT_STARTED" && (period.tax_type === "VAT"
        ? <p>매출 공급가액 {source.sales_supply} · 매출세액 {source.output_tax} · 매입 공급가액 {source.purchase_supply} · 매입세액 {source.purchase_tax} · 공제대상 매입세액 {source.deductible_input_tax}</p>
        : <p>순지급 {source.net_payments} · 원천세 {source.withholding_tax} · 지방세 {source.local_tax}</p>)}
      </>}
      <h3>은행·카드 대사</h3>
      {source.reconciliation_visible ? <>
        <p>거래일 기준 현재 상태입니다. 대사 초안과 해제 내역은 확정액에 포함하지 않습니다. 세무 금액과 합산하지 마세요.</p>
        <Link href="/bank-reconciliation">은행 대사 확인</Link>{" · "}
        <Link href="/card-reconciliation">카드 대사 확인</Link>
      </> : <p>은행·카드 상세 조회 권한이 없어 검증 안내만 표시합니다.</p>}
      {source.sheets.some(sheet => sheet.title === "재고 수불·평가") &&
        <p><Link href="/inventory">재고 수불부에서 GL 차이와 증빙 확인</Link></p>}
      {source.sheets.map(sheet => <details key={sheet.title}>
        <summary>{sheet.title} · {sheet.rows.length}행</summary>
        <div style={{ overflowX: "auto" }}><table><thead><tr>{sheet.columns.map(col => <th key={col}>{col}</th>)}</tr></thead>
          <tbody>{sheet.rows.map((row, i) => <tr key={i}>{row.map((cell, j) => <td key={j}>{cell || "—"}</td>)}</tr>)}</tbody></table></div>
      </details>)}
      {!source.details_visible && period.tax_type !== "WITHHOLDING" && <p>상세 조회 권한이 없어 검증 항목만 표시합니다.</p>}
      {!book && <><h3>기간 말 지급·수금 근거</h3>
      {!source.payment_details_allowed ? <p>정산 상세 조회 권한이 필요합니다.</p>
        : !source.payment_proofs.length ? <p>직접 연결된 정산 근거가 없습니다. 거래가 0건이라는 의미는 아닙니다.</p>
        : <><p>직접 연결된 배분만 표시합니다. 여러 행에 반복되는 정산 총액과 잔액은 합산하지 마세요.</p>
          {source.payment_proofs.map((p, i) => <details key={p.fact_id + i}>
            <summary>{p.kind === "AR" ? "수금" : "지급"} · {p.status === "REVERSED" ? "정산 취소" : p.status} · 배분 {paymentValue(p.allocated)} · 미결제 {paymentValue(p.outstanding)}</summary>
            {p.reversal_date && <p>취소 유효일 {p.reversal_date} · {(p.reversal_ids ?? []).map(id =>
              <Link key={id} href={`/journals#journal-${id}`}>역분개 전표 {id} </Link>)}</p>}
            {p.applications?.map(([id, day, amount]) =>
              <p key={id}><Link href={`/journals#journal-${id}`}>후속 배분 전표</Link> · {day} · {paymentValue(amount)}</p>)}
            <p>사실 {p.fact_id} · 거래처 {p.counterparty_id ?? "미확인"}</p>
            <p>원거래 {p.origin_id ?? "미연결"} · {p.origin_date} · {paymentValue(p.origin_amount)}</p>
            <p>정산 {p.settlement_id ?? "미연결"} · {p.settlement_date} · 총액 {paymentValue(p.payment_amount)} · 미배분 {paymentValue(p.unapplied)}</p>
            {p.origin_journal_id && <Link href={"/journals#journal-" + p.origin_journal_id}>원전표 {p.origin_journal_id}</Link>}
            {p.payment_journal_id && <p><Link href={"/journals#journal-" + p.payment_journal_id}>정산 전표 {p.payment_journal_id}</Link></p>}
            <p>원거래 증빙 {p.origin_evidence_ids.join(", ") || "미확인"} · 정산 증빙 {p.evidence_ids.join(", ") || "미확인"}</p>
            <p>{p.issues.join(" · ")}</p>
          </details>)}</>}
      </>}
      <h3>검토 항목</h3>
      <ul>{source.checks.map((check, index) => <li key={check.code + index}>
        {check.severity} · {check.code} · {check.guidance}
        {check.source_id && <div><code>{checkOrigin([...source.vat_items, ...source.withholding_items], check.source_id)}</code></div>}
      </li>)}</ul>
      {company.permissions.includes("transaction.read") && <Link href="/transactions">거래 및 증빙 확인</Link>}
      {stale && <p role="alert">원천이 변경됐습니다. 세무자료 검증을 다시 요청하세요.</p>}
      {!book && <>{!agent && company.permissions.includes("tax.treatment.propose") &&
        <FactForm companyId={companyId} periodId={period.id} vat={period.tax_type === "VAT"}
          candidates={source.candidates} facts={[...source.vat_items, ...source.withholding_items]}
          saved={() => { setSource(null); refresh(value => value + 1); }} />}
      <details><summary>거래·증빙 근거</summary>
        <ul>{[...source.vat_items, ...source.withholding_items].map(fact => <li key={fact.id}>
          세무 원천 {fact.id} · revision {fact.revision} · 거래 {fact.transaction_id} · 증빙 {fact.evidence_id ?? "누락"}
          <dl>{reviewRows(fact).map(([label, value]) =>
            <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
            <dt>등록된 검토 근거</dt><dd>{fact.rule_reference}</dd>
            <dt>거래 버전</dt><dd>{fact.transaction_version}</dd>
            <dt>거래 digest</dt><dd><code>{fact.source_digest}</code></dd>
          </dl>
        </li>)}</ul>
      </details>
      </>}
      <p>{reviewed ? "현재 원천의 검토가 기록됐습니다." : "세무 검토자 권한으로 현재 검토 항목 확인을 기록하세요."}</p>
      {!reviewed && canReview && !source.details_visible && <p>검증 항목만 확인합니다. 권한이 없는 상세 금액과 파일은 검토 범위에서 제외됩니다.</p>}
      {!reviewed && canReview && <button type="button" disabled={busy || !!stale || (book && !source.package_source_valid)} onClick={() => void record(null)}>검토 항목 확인 기록</button>}
      <p>검토 기록은 신고 승인이 아닙니다. 미비자료는 전달 체크리스트에서 확인하세요.</p>
      <label>형식 <select value={format} onChange={event => setFormat(event.target.value as Format)}>
        <option>XLSX</option><option>PDF</option><option>CSV</option>
      </select></label>
      <p>{book ? "장부 기준 · 시산표와 월별 검토 항목은 XLSX 또는 CSV, 요약은 PDF" : format === "XLSX" ? "요약·거래별 명세·전달 체크리스트 시트" :
        format === "CSV" ? "행 유형별 요약·상세·검증 자료" : "검토 요약·원천 근거·전달 체크리스트"}</p>
      {accessProblem && <p role="alert">{accessProblem}</p>}
      <button type="button" disabled={busy || !reviewed || packageBlocked} onClick={() => void record(format)}>검토자료 생성</button>
    </>}
    <h3>검토 및 생성 이력</h3>
    <details><summary>AI 회계팀 실행 근거</summary>
      <ul>{traces.map(trace => <li key={trace.id}>
        {trace.created_at} · {trace.tool_code} · 요청자 {trace.actor_id} · 원천 <code>{trace.source_digest}</code>
        {trace.package_id && <> · 생성본 {trace.package_id}</>}
      </li>)}</ul>
    </details>
    <ul>{history.map(event => <li key={event.id}>
      {event.created_at} · {event.format ?? "검토 기록"} · {event.id} · {event.actor_id} · {event.source_digest === source?.source_digest ? "현재 원천" : "이전 또는 미확인 원천"}
      {" · "}<code>{event.source_digest}</code>
      {event.format && <><br />다운로드 허용 {event.download_count}회 · 최근 {event.last_download_at ?? "기록 없음"}<br />SHA-256 <code>{event.file_sha256}</code>{" "}
        {event.includes_inventory && !["inventory.read", "journal.read", "ledger.read", "report.download_history"].every(code => company.permissions.includes(code)) ? "재고 상세 권한 필요" : event.includes_reconciliation && (!source?.reconciliation_visible || !company.permissions.includes("report.download_history")) ? "은행·카드 조회 권한 필요" : (book || event.includes_assets) && (!source?.details_visible || !company.permissions.includes("report.download_history")) ? "회계 상세 권한 필요" : event.includes_settlements && !canReadSettlement(company.permissions)
          ? "정산 상세 권한 필요"
          : <button type="button" onClick={() => void download(event)}>{event.includes_settlements ? "정산 포함 다운로드" : "다운로드"}</button>}</>}
    </li>)}</ul>
  </section>;
}

// 회사가 바뀌면 이전 요청, 파일 링크 및 AI 미리보기를 함께 폐기한다.
export function TaxWorkspace(props: { company: Company; initialPeriod?: string; agent?: boolean }) {
  return <CompanyTaxWorkspace key={props.company.id} {...props} />;
}

function CompanyTaxWorkspace({ company, initialPeriod = "", agent = false }: { company: Company; initialPeriod?: string; agent?: boolean }) {
  const [periods, setPeriods] = useState<TaxPeriod[] | null>(null);
  const [periodId, setPeriodId] = useState(initialPeriod);
  const [question, setQuestion] = useState("");
  const [preview, setPreview] = useState<{ periodId: string; result: Preview } | null>(null);
  const [error, setError] = useState("");
  const period = periods?.find(period => period.id === periodId);
  const request = useRef(0);
  const [setupRevision, reload] = useState(0);
  const currentPreview = preview?.periodId === periodId ? preview.result : null;

  useEffect(() => {
    let active = true;
    authenticatedRequest<TaxPeriod[]>("/tax/periods", { headers: { "X-Company-ID": company.id } })
      .then(result => { if (active) setPeriods(result); })
      .catch(error => { if (active) setError(explain(error)); });
    return () => { active = false; };
  }, [company.id, setupRevision]);

  async function validate() {
    if (!period) return;
    const problem = requestProblem(question, period);
    if (problem) {
      setError(problem);
      return;
    }
    setError("");
    setPreview(null);
    // 먼저 보낸 요청이 늦게 끝나더라도 최신 검증 결과를 덮어쓰지 않도록 순서를 기록한다.
    const invocation = ++request.current;
    try {
      const result = await authenticatedRequest<Preview>(
        "/agent/queries/tax-preparation?period_id=" + encodeURIComponent(period.id),
        { headers: { "X-Company-ID": company.id } },
      );
      if (invocation === request.current) setPreview({ periodId: period.id, result });
    } catch (error) {
      if (invocation === request.current) setError(explain(error));
    }
  }

  return <section>
    <h2>세무 검토자료 준비</h2>
    {!agent && <SetupForms companyId={company.id} permissions={company.permissions} saved={id => {
      setError("");
      if (id) setPeriodId(id);
      reload(value => value + 1);
    }} />}
    <p>세무신고용 확정 서식이 아닌 검토자료 · 선택한 기간과 기등록 원천을 사용합니다.</p>
    {error && <p role="alert">{error}</p>}
    {periods === null && !error && <p role="status">세무 기간을 불러오는 중…</p>}
    {periods?.length === 0 && <p>등록된 세무 기간이 없습니다.</p>}
    <label>세무 유형·기간 <select value={periodId} onChange={event => {
      request.current += 1; setPeriodId(event.target.value); setPreview(null); setError("");
    }}>
      <option value="">기간 선택</option>
      {periods?.map(period => <option key={period.id} value={period.id}>
        {({VAT:"부가세", WITHHOLDING:"원천세", INCOME:"소득세 장부", CORPORATE:"법인세 장부"})[period.tax_type]} · {period.period_start} ~ {period.period_end}
      </option>)}
    </select></label>
    {agent && <form onSubmit={event => { event.preventDefault(); void validate(); }}>
      <label>세무자료 요청 <input maxLength={500} value={question} onChange={event => {
        request.current += 1;
        setQuestion(event.target.value);
        setPreview(null);
        setError("");
      }}
        placeholder="선택 기간 부가세 자료 정리해 줘" /></label>
      <button disabled={!period || !question.trim()}>검증 요청</button>
    </form>}
    {currentPreview && <><p>{currentPreview.data.status} · {currentPreview.data.coverage.join(" · ")} · 검토 항목 {currentPreview.data.checks.filter(check => check.severity !== "PASS").length}건 · <Link href={currentPreview.data.next_path}>세무 검토 화면</Link></p>
      <ul>{currentPreview.data.checks.filter(check => check.severity !== "PASS").map((check, i) =>
        <li key={i}>{check.code} · {check.guidance} {check.source_id}</li>)}</ul></>}
    {period && (!agent || currentPreview) && <PreparationPanel key={period.id + ":" + setupRevision}
      company={company} period={period} agent={agent} previewDigest={currentPreview?.data.source_digest} />}
  </section>;
}
