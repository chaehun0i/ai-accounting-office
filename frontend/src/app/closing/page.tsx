// 현재 회사의 회계기간을 기준으로 마감 검사와 승인 절차를 시작한다.
"use client";

import { Suspense } from "react";
import { useSearchParams } from "next/navigation";
import { ClosingWorkspace } from "@/features/closing/closing-workspace";
import { CompanyPage } from "@/features/navigation/office-shell";

function JourneyPage() {
  const query = useSearchParams().toString();
  return <CompanyPage href="/closing">{company => <ClosingWorkspace key={`${company.id}:${query}`} company={company} query={query} />}</CompanyPage>;
}

export default function Page() {
  return <Suspense fallback={<p role="status">업무 화면 불러오는 중…</p>}><JourneyPage /></Suspense>;
}
