// 은행 거래 대사 화면에 선택한 회사의 원천 범위를 전달한다.
"use client";
import { CompanyPage } from "@/features/navigation/office-shell";
import { BankWorkspace } from "@/features/finance/bank-workspace";
export default function Page() { return <CompanyPage href="/bank-reconciliation">{company => <BankWorkspace key={company.id} company={company} kind="BANK" />}</CompanyPage>; }
