// 선택한 회사의 기표 내역을 원장 기준으로 확인한다.
"use client";
import { CompanyPage } from "@/features/navigation/office-shell";
import { LedgerWorkspace } from "@/features/accounting/ledger-workspace";
export default function Page() { return <CompanyPage href="/ledger">{company => <LedgerWorkspace company={company} mode="ledger" />}</CompanyPage>; }
