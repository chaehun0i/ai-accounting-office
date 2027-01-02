// 수량과 환산계수는 Decimal 정밀도를 보존하도록 문자열로 전달한다.
export function inventoryOperationBody(form: FormData): string {
  return JSON.stringify(Object.fromEntries(
    Array.from(form.entries())
      .filter(([, value]) => value !== "")
      .map(([key, value]) => [key, key === "expected_version" ? Number(value) : value]),
  ));
}
