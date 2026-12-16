// 선택한 회사에 속한 파일 가져오기 작업을 시작한다.
"use client";
import { CompanyPage } from "@/features/navigation/office-shell";
import { DataImport } from "@/features/imports/data-import";
export default function Page() { return <CompanyPage href="/imports">{company => <DataImport key={company.id} company={company} />}</CompanyPage>; }
