// 회사별 세무 검토자료를 준비하는 화면이며 법정 신고를 실행하지 않는다.
"use client";

import { Suspense } from "react";
import { useSearchParams } from "next/navigation";
import { CompanyPage } from "@/features/navigation/office-shell";
import { TaxWorkspace } from "@/features/tax-preparation/workspace";

function TaxPage() {
  const period = useSearchParams().get("period") ?? "";
  return <CompanyPage href="/tax-preparation">{company =>
    <TaxWorkspace key={company.id + period} company={company} initialPeriod={period} />
  }</CompanyPage>;
}

export default function Page() {
  return <Suspense fallback={<p role="status">세무 기간을 불러오는 중…</p>}><TaxPage /></Suspense>;
}
