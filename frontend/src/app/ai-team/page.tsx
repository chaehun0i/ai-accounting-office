// 현재 회사의 권한 범위에서 회계 질문과 검토 요청을 시작한다.
"use client";

import { Suspense } from "react";
import { useSearchParams } from "next/navigation";
import { AccountingQueryWorkspace } from "@/features/ai-team/accounting-query-workspace";
import { askContextKey, parseAskContext } from "@/features/ai-team/context";
import { CompanyPage } from "@/features/navigation/office-shell";

import { InventoryWorkspace } from "@/features/accounting/inventory-workspace";
import { SettlementQuery } from "@/features/finance/settlement-query";
import { TaxWorkspace } from "@/features/tax-preparation/workspace";

export default function Page() {
  return <Suspense fallback={<p role="status">AI 회계팀을 불러오고 있습니다…</p>}><AIPage /></Suspense>;
}

function AIPage() {
  const params = useSearchParams();
  const context = parseAskContext(params);
  return <CompanyPage href="/ai-team">{company =>
    <>{company.permissions.includes("period.read") &&
      <AccountingQueryWorkspace key={askContextKey(company.id, context)} company={company} context={context} />}
    {company.permissions.includes("inventory.read") && <InventoryWorkspace key={"inventory-"+company.id} company={company} agent />}
    {(company.permissions.includes("receivable.read") || company.permissions.includes("payable.read")) && <SettlementQuery key={"settlement-"+company.id} company={company} />}
    {company.permissions.includes("tax.read") && <TaxWorkspace key={company.id} company={company} agent />}</>
  }</CompanyPage>;
}
