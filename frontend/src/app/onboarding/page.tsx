// 선택한 회사의 기초자료 입력과 기존 장부 이관 준비를 이어간다.
"use client";
import { CompanyPage } from "@/features/navigation/office-shell";
import { OnboardingWorkspace } from "@/features/onboarding/onboarding-workspace";
export default function Page() { return <CompanyPage href="/onboarding">{company => <OnboardingWorkspace company={company} />}</CompanyPage>; }
