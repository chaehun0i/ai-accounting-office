"use client";

import { Suspense } from "react";
import { useSearchParams } from "next/navigation";
import { CompanyPage } from "@/features/navigation/office-shell";
import { ReportCenter } from "@/features/reporting/report-center";

function JourneyPage() {
  const query = useSearchParams().toString();
  return <CompanyPage href="/reports">{company => <ReportCenter key={`${company.id}:${query}`} company={company} query={query} />}</CompanyPage>;
}

export default function Page() {
  return <Suspense fallback={<p role="status">업무 화면 불러오는 중…</p>}><JourneyPage /></Suspense>;
}
