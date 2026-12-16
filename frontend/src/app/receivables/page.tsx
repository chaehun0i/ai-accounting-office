// 공통 정산 화면을 수금할 채권 기준으로 열어 지급과 구분한다.
"use client";
import { CompanyPage } from "@/features/navigation/office-shell";
import { FinanceWorkspace } from "@/features/finance/finance-workspace";
export default function Page() { return <CompanyPage href="/receivables">{company => <FinanceWorkspace key={company.id} company={company} kind="AR" />}</CompanyPage>; }
