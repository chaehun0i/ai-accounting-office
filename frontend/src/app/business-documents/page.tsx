// 현재 회사의 매출·매입 문서와 연결된 거래를 확인하는 진입점이다.
"use client";
import { DocumentWorkspace } from "@/features/business-documents/document-workspace";
import { CompanyPage } from "@/features/navigation/office-shell";
export default function Page() { return <CompanyPage href="/business-documents">{company => <DocumentWorkspace key={company.id} company={company} />}</CompanyPage>; }
