"use client";
import { CompanyPage } from "@/features/navigation/office-shell";
import { InventoryWorkspace } from "@/features/accounting/inventory-workspace";

// 회사가 바뀌면 이전 원천과 입력 중이던 정정값을 함께 폐기한다.
export default function Page() {
  return <CompanyPage href="/inventory">{company => <InventoryWorkspace key={company.id} company={company} />}</CompanyPage>;
}
