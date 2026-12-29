// 원거래 버전과 세무 사실의 정정 차수는 서로 독립적으로 바뀐다.
type Source = {
  id: string; revision: number; transaction_id: string; transaction_version: number;
  evidence_id: string | null; source_digest: string; rule_reference: string;
};

export type VatFact = Source & {
  direction: string; tax_category: string; deductible_status: string;
  supply_amount: string; tax_amount: string; reason_code: string;
};
export type PaymentFact = Source & {
  payment_date: string; payee_id: string; income_type: string;
  gross_amount: string; taxable_base: string; withholding_tax: string;
  local_tax: string; net_amount: string;
};
export type Fact = VatFact | PaymentFact;

/**
 * 거래 유형별로 검토자가 대조할 항목을 구성한다.
 * 큰 금액의 소수 자릿수가 손실되지 않도록 서버가 보낸 금액 문자열을 그대로 쓴다.
 * 공제 여부나 순지급액을 화면에서 다시 판단하거나 계산하지 않는다.
 */
export function reviewRows(fact: Fact): [string, string][] {
  if ("tax_category" in fact) return [
    ["거래 구분", fact.direction === "INFLOW" ? "매출" : "매입"],
    ["세무 분류", fact.tax_category], ["공급가액", fact.supply_amount],
    ["세액", fact.tax_amount], ["공제 상태", fact.deductible_status], ["사유", fact.reason_code],
  ];
  return [
    ["지급일", fact.payment_date], ["지급 대상", fact.payee_id], ["소득 구분", fact.income_type],
    ["총지급액", fact.gross_amount], ["과세표준", fact.taxable_base],
    ["원천세", fact.withholding_tax], ["지방세", fact.local_tax], ["순지급액", fact.net_amount],
  ];
}

// 검증 코드에 따라 사실 ID 또는 거래 ID가 내려온다. 원천 표시만 연결하고 판정은 서버에 맡긴다.
export function checkOrigin(facts: Pick<Fact, "id" | "transaction_id" | "revision">[], id: string | null) {
  if (!id) return null;
  const fact = facts.find(row => row.id === id || row.transaction_id === id);
  return fact
    ? `거래 ${fact.transaction_id} · 세무 사실 ${fact.id} · 차수 ${fact.revision}`
    : `원천 ${id}`;
}

export function scopeLabel(count: number, vat: boolean) {
  if (!count) return "등록 자료 없음 · 실제 거래가 0건인지 확인되지 않았습니다.";
  return vat
    ? `등록된 부가세 거래 ${count}건 기준 · 미분류 거래는 합계에서 제외합니다.`
    : `등록된 지급 ${count}건 기준 · 전체 지급 내역의 완전성은 미검증입니다.`;
}

// 문장으로 세무 기간을 새로 만들거나 세법상 신고기간을 추정하지 않는다.
// 지원하는 상대 날짜는 선택된 달력 구간과 일치할 때만 조회한다.
export function requestProblem(
  text: string,
  period: { tax_type: "VAT" | "WITHHOLDING" | "INCOME" | "CORPORATE"; period_start: string; period_end: string },
  now = new Date(),
): string | null {
  const q = text.replace(/\s+/g, "");
  if (/신고|납부|제출|승인|과세표준|세액|세무조정|홈택스|이체|대사확정|대사해제|자동배분|손금|공제판정/.test(q)) {
    return "회계·세무 검토자료 조회만 지원합니다. 신고·납부·승인은 실행하지 않습니다.";
  }
  const income = /소득세/.test(q);
  const corporate = /법인세/.test(q);
  const asset = /고정자산|상각/.test(q);
  const inventory = /재고|수불|매출원가/.test(q);
  const book = ["CORPORATE", "INCOME"].includes(period.tax_type);
  if ((income && period.tax_type !== "INCOME") || (corporate && period.tax_type !== "CORPORATE") ||
      (asset && period.tax_type === "WITHHOLDING") || ((inventory || /손익/.test(q)) && !book)) {
    return "요청한 자료 유형과 일치하는 세무 기간을 선택하세요.";
  }
  const vat = /부가세|부가가치세|VAT|매입|매출(?!원가)/i.test(q);
  const withholding = /원천세|지급자료/.test(q);
  if ((vat && period.tax_type !== "VAT") || (withholding && period.tax_type !== "WITHHOLDING") ||
      (!vat && !withholding && !/(은행|카드).*대사/.test(q) && !asset && !inventory && !income && !corporate && !/세무|검토자료|손익|세무사/.test(q))) {
    return "선택한 기간의 세무 유형에 맞는 검토자료 요청을 입력하세요.";
  }
  const relative = q.match(/지난달|이번분기|올해/g) ?? [];
  if (/\d|작년|지난분기|이번달|전월|금월|다음달|상반기|하반기/.test(q) || relative.length > 1) {
    return "기간을 직접 선택한 뒤 ‘선택 기간 검토자료’로 요청하세요.";
  }
  if (relative.length) {
    const local = new Intl.DateTimeFormat("en-US", {
      year: "numeric", month: "numeric", timeZone: "Asia/Seoul",
    }).formatToParts(now);
    const year = Number(local.find(p => p.type === "year")?.value);
    const month = Number(local.find(p => p.type === "month")?.value) - 1;
    const quarter = relative[0] === "이번분기";
    const annual = relative[0] === "올해";
    const first = annual ? 0 : quarter ? month - month % 3 : month - 1;
    const iso = (m: number, day: number) => new Date(Date.UTC(year, m, day)).toISOString().slice(0, 10);
    const start = iso(first, 1);
    const end = iso(first + (annual ? 12 : quarter ? 3 : 1), 0);
    if (start !== period.period_start || end !== period.period_end) {
      return `요청한 기간(${start} ~ ${end})과 선택한 기간이 다릅니다. 세무 기간을 확인하세요.`;
    }
  }
  return null;
}

// 미확정 배분과 확정된 영 잔액을 구분하고 서버의 소수 자릿수를 유지한다.
export function paymentValue(value: string | null) {
  return value ?? "미확인";
}

export function canReadSettlement(permissions: readonly string[]) {
  return ["receivable.read", "payable.read", "journal.read", "evidence.read"].every(code => permissions.includes(code));
}

// 서버가 실제로 내보내는 명세에 맞춰 권한 부족과 원천 검증 실패를 구분한다.
export function packageAccessProblem(
  book: boolean,
  source: { details_visible: boolean; sheets: readonly unknown[] },
  permissions: readonly string[],
): string | null {
  if (book && !source.details_visible) return "장부 상세 조회 권한이 필요합니다.";
  if ((book || source.sheets.length > 0) && !permissions.includes("report.export")) {
    return "상세 명세가 포함된 자료는 보고서 내보내기 권한이 필요합니다.";
  }
  return null;
}
