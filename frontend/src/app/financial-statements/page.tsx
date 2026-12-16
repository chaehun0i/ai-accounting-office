// 회사별 마감 원천에서 개별 제표와 승인 세트를 조회하는 화면을 연다.
"use client";

import { Suspense } from "react";
import { useSearchParams } from "next/navigation";
import { CompanyPage } from "@/features/navigation/office-shell";
import { FinancialStatements } from "@/features/reporting/financial-statements";

function JourneyPage() {
  const query = useSearchParams().toString();
  return <CompanyPage href="/financial-statements">{company => <FinancialStatements key={`${company.id}:${query}`} company={company} query={query} />}</CompanyPage>;
}

export default function Page() {
  return <Suspense fallback={<p role="status">업무 화면 불러오는 중…</p>}><JourneyPage /></Suspense>;
}
