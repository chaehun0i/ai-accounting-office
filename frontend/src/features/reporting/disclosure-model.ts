// 주석 요청의 회사와 기간을 대조해 이전 조회 결과가 현재 화면에 섞이지 않게 한다.
export type DisclosureRequestScope = {
  companyId: string;
  periodId: string;
  generation: number;
};

export function isCurrentDisclosureRequest(
  request: DisclosureRequestScope,
  current: DisclosureRequestScope,
): boolean {
  return request.companyId === current.companyId
    && request.periodId === current.periodId
    && request.generation === current.generation;
}
