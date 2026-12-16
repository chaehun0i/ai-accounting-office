// 카드 거래와 장부의 대응 관계를 선택한 회사 안에서 확인한다.
"use client";
import { CompanyPage } from "@/features/navigation/office-shell";
import { BankWorkspace } from "@/features/finance/bank-workspace";
export default function Page() { return <CompanyPage href="/card-reconciliation">{company => <BankWorkspace key={company.id} company={company} kind="CARD" />}</CompanyPage>; }
