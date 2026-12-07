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
