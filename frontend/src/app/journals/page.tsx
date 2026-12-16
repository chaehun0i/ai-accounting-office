// 회계 전표 목록과 원천에서 전달된 전표 상세를 같은 화면에서 다룬다.
"use client";
import { CompanyPage } from "@/features/navigation/office-shell";
import { JournalWorkspace } from "@/features/accounting/journal-workspace";
export default function Page() { return <CompanyPage href="/journals">{company => <JournalWorkspace key={company.id} company={company} />}</CompanyPage>; }
