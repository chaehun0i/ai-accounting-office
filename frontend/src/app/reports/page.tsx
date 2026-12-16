// 선택한 회사에서 생성한 보고서의 이력과 다운로드를 확인한다.
"use client";

import Link from "next/link";
import { Suspense } from "react";
import { useSearchParams } from "next/navigation";
import { CompanyPage } from "@/features/navigation/office-shell";
import { ReportCenter } from "@/features/reporting/report-center";

function JourneyPage() {
  const query = useSearchParams().toString();
  return <CompanyPage href="/reports">{company => <><ReportCenter key={`${company.id}:${query}`} company={company} query={query} />
    {company.permissions.includes("tax.read") && <Link href="/tax-preparation">세무 검토자료 생성·이력</Link>}</>}</CompanyPage>;
}

export default function Page() {
  return <Suspense fallback={<p role="status">업무 화면 불러오는 중…</p>}><JourneyPage /></Suspense>;
}
