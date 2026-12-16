// 공통 정산 화면을 지급할 채무 기준으로 열어 수금과 구분한다.
"use client";
import { CompanyPage } from "@/features/navigation/office-shell";
import { FinanceWorkspace } from "@/features/finance/finance-workspace";
export default function Page() { return <CompanyPage href="/payables">{company => <FinanceWorkspace key={company.id} company={company} kind="AP" />}</CompanyPage>; }
