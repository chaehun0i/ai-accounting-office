// 회사의 원거래를 검토하고 전표 작성으로 이어지는 업무를 시작한다.
"use client";
import { CompanyPage } from "@/features/navigation/office-shell";
import { TransactionWorkspace } from "@/features/transactions/transaction-workspace";
export default function Page() { return <CompanyPage href="/transactions">{company => <TransactionWorkspace company={company} />}</CompanyPage>; }
