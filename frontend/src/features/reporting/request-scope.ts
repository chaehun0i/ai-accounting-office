/** 화면 범위가 바뀌면 모든 요청을 무효화하고 같은 작업 안에서는 최신 응답만 채택한다. */
export class RequestScope {
  private epoch = 0;
  private lanes = new Map<string, number>();

  invalidate() { this.epoch += 1; this.lanes.clear(); }

  start(lane: string): () => boolean {
    // 같은 기간을 다시 선택해도 이전 방문에서 시작한 응답이 살아나지 않도록 세대를 고정한다.
    const epoch = this.epoch;
    const sequence = (this.lanes.get(lane) ?? 0) + 1;
    this.lanes.set(lane, sequence);
    return () => epoch === this.epoch && this.lanes.get(lane) === sequence;
  }
}
