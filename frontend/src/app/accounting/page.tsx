// 현재 회사의 회계 설정을 열어 다른 회사의 설정과 섞이지 않게 한다.
"use client";
import { CompanyPage } from "@/features/navigation/office-shell";
import { SettingsWorkspace } from "@/features/accounting/settings-workspace";
export default function Page() { return <CompanyPage href="/accounting">{company => <SettingsWorkspace company={company} />}</CompanyPage>; }
