// 경로별 아이콘과 안내 문구를 한곳에서 관리해 메뉴와 본문 설명을 맞춘다.
import { BookOpen, Bot, Building2, ClipboardList, FileInput, Home, ListChecks, ReceiptText, Settings2, Table2, type LucideIcon } from "lucide-react";
export const routeIcons: Record<string, LucideIcon> = {
  "/": Home, "/companies": Building2, "/onboarding": ListChecks, "/imports": FileInput,
  "/transactions": ReceiptText, "/journals": ClipboardList, "/ledger": BookOpen,
  "/receivables": ReceiptText, "/payables": ReceiptText,
  "/business-documents": ReceiptText,
  "/bank-reconciliation": ReceiptText, "/card-reconciliation": ReceiptText,
  "/trial-balance": Table2, "/accounting": Settings2,
  "/closing": ListChecks,
  "/financial-statements": Table2,
  "/reports": Table2,
  "/ai-team": Bot,
};
export const routeDescriptions: Record<string, string> = {
  "/": "회계 업무의 준비부터 승인과 장부 확인까지 한곳에서 이어가세요.",
  "/companies": "함께 관리할 회사를 선택하고 이용 권한을 확인합니다.",
  "/onboarding": "기본 정보를 입력하고 회계 시작에 필요한 내용을 준비합니다.",
  "/imports": "파일을 미리 확인한 뒤 선택한 자료만 안전하게 접수합니다.",
  "/transactions": "경제적 사건과 원본 증빙을 기록하고 확인합니다.",
  "/bank-reconciliation": "은행 명세와 기존 거래·수금·지급 자료를 연결하고 장부 잔액과 비교합니다.",
  "/card-reconciliation": "카드 원천의 승인·취소·환불을 확인하고 기존 회계 자료와 대사합니다.",
  "/business-documents": "매출·매입 문서를 검토하고 확정하여 거래와 채권·채무에 연결합니다.",
  "/journals": "분개를 작성하고 별도 검토자의 승인 후 장부에 반영합니다.",
  "/receivables": "거래처별 받을 금액과 수금 배분을 확인하고 원장과 대사합니다.",
  "/payables": "거래처별 지급할 금액과 지급 배분을 확인하고 원장과 대사합니다.",
  "/ledger": "장부에 반영된 계정별 내역과 누적잔액을 확인합니다.",
  "/trial-balance": "회계기간별 차변·대변과 계정 잔액을 함께 확인합니다.",
  "/closing": "차단 항목과 조정 전표를 검토하고 별도 승인 후 회계기간을 마감합니다.",
  "/financial-statements": "마감된 기간의 장부에서 재무상태표와 손익계산서를 생성하고 숫자의 출처를 확인합니다.",
  "/reports": "마감된 재무제표와 재무비율을 기간별 파일로 생성하고 이력과 다운로드를 확인합니다.",
  "/ai-team": "선택한 회사와 회계기간의 마감 상태·재무제표를 근거와 함께 질문하세요.",
  "/accounting": "초기 설정 이후 회사정보와 회계 기준을 필요한 항목별로 관리합니다.",
};
