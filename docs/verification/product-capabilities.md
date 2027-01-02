# 제품 지원 범위와 잔여 완료 조건

병합 기준선은 [#177 병합 시점](https://github.com/chaehun0i/ai-accounting-office/pull/177) main `eb20d9d`입니다. 창고 이동·실사·반품은 해당 변경 PR의 검토 범위입니다. 설계 기준은 Git에서 제외된 로컬 `docs/AI_Accounting_Office_v0.2.7_통합설계_정본/`입니다. 아래 표는 기능별 지원 경계이며 운영 출시 판정은 별도로 진행합니다.

| 업무 | 현재 지원 | 남은 완료 조건과 코드 근거 |
| --- | --- | --- |
| 전표·원장·마감 | 독립 승인·POSTED·기간잠금·GL/TB·월마감 | 연말 hard-close 원천 identity와 ADJUSTED/POST_CLOSING 계약. `closing/application/service.py`, `accounting/journals/infrastructure/models.py` |
| BS/IS/CF/SCE | 관계형 Snapshot·원천 대사·조회·Export | SCE 물리적 손익 대체의 IS 충돌은 차단 유지. [#112](https://github.com/chaehun0i/ai-accounting-office/issues/112). `reporting/equity/service.py` |
| Notes | 구조화 Fact·Narrative·독립 승인·불변 revision·Export | 미지원 Asset/Inventory/Tax 세부 공시를 추정하지 않음. `reporting/disclosures/` |
| 비교 재무제표 | 같은 taxonomy BS/IS·표시 재분류·독립 승인·Export | CF/SCE/Notes 비교, taxonomy bridge와 restatement 미지원. `reporting/comparatives/` |
| 전체 제표 세트 승인 | 다섯 원천 고정·독립 승인·Export, #142에서 월마감과 승인 세트 인계 | BS/IS GENERATED는 세트 승인과 구분. [계약](../accounting/statement-set-approval.md) |
| 고정자산 | [기표된 취득 전표 연결·정액법 상각·독립 승인·월말 GL 대사와 명세](../accounting/fixed-asset-depreciation-rules.md) | 처분·손상·세무상 상각 제외 |
| [재고 수불부](../accounting/inventory.md) | 품목·창고, 입고 전표, FIFO·이동평균 출고 초안, 승인·기표, 월말 GL 대사, 명세 및 AI 조회 | 개인·법인 장부 검토자료에 재고 근거 제공. 검토 범위는 승인된 창고 이동, 실사·부족 조정·폐기·감모, 원수불과 일치하는 단일 전량 반품. 초과 조정, 복합 반품 및 원가 배부는 후속 |
| 세무 | [VAT·원천세 원천 검증, 사람 검토, 패키지 생성·다운로드와 AI 인계](../accounting/tax-preparation-handoff.md). 기간 말 직접 연결된 정산 근거 검토, 월별 자산 명세 및 소득세·법인세 장부 검토 | 지급자료 완전성, 법정 규칙·효력일, 신고 서식 및 세무사 검증 필요 |
| AR/AP 실무 예외 | #177에서 병합한 확정 정산 역분개와 기준일별 잔액, 기표된 선수금·선급금 대체의 후속 적용 | 거래처·표준 계정이 확인되는 원화 거래. 대손·상계·후속 배분 취소 제외. `finance/settlements/` |
| Agent | Registry→Application 조회·초안·공동 검토·비교 검토·사람 확인 승인본 Export | 다른 변경성 Action, 상시 worker·취소·장애 복구 운영 필요. 기존 Tool 지원 범위와 구분 |
| 계정·팀 | 인증·회사 격리·초대·RBAC. [PR #138](https://github.com/chaehun0i/ai-accounting-office/pull/138)에서 일반 구성원 역할 변경·회수·권한 확대 독립 승인·감사 이력 검증 | 계정 복구·이메일 검증·관리자 자체 변경·소유권 이전·회수된 멤버십 복구는 별도 범위. [팀 접근 관리 계약](../platform/identity-company.md#팀-접근-검토) |
| 배포 준비 | liveness와 DB/migration readiness. [운영 관측·알림·대응](../platform/incident-response.md)은 [#140](https://github.com/chaehun0i/ai-accounting-office/pull/140)에서 병합 | 운영 환경 배포, 외부 알림, 관측·capacity 실측, 배포/롤백 훈련 필요 |
| 복구·출시 | 합성 Pilot, DB·파일 일관 백업과 격리 복원, 월간 훈련 이력·준비성·장애 증빙 연결. [운영 절차](../platform/accounting-recovery.md#월간-훈련-기록) | 운영 스케줄 등록 및 연속 훈련, PITR/WAL, 오프사이트, 운영 RPO≤15분/RTO≤4시간 실측, 실제 고객 Pilot·최종 Release Gate 필요 |
| 실제 고객 Pilot | [내부 실행과 독립 검토](accounting-pilot-workflow.md) 지원, 실제 고객 검증 미완료 | 허가된 원천·기준 장부 대사와 독립 검토자 확인 필요 |

## 후속 로드맵

1. 원가 배부와 재공품 대사 계약을 검토한다.
2. 실사 초과 조정·복합 반품, AR/AP 후속 배분 취소와 복합 재배분의 정정 정책을 확인한다.
3. 세무 검토자료는 검증된 원천부터 확장한다. 고정자산 처분·손상과 세무상 상각 판단은 별도 정책이 필요하다.

[연말 손익 대체 ADR](../accounting/year-end-closing-adr.md)은 승인 대기다. 운영 환경에서는 [장애 대응](../platform/incident-response.md)과 복구 성능을 검증해야 한다. 핵심 기능 범위를 확정한 뒤 테스트·코드 정리와 최종 Release Gate를 진행한다.

지원 기능의 최신 계약은 [Report Center](../accounting/report-periods.md), [SCE 대사](../accounting/equity-reconciliation-workflow.md), [비교 재무제표](../accounting/comparative-financial-statements.md), [서비스 readiness](../platform/service-readiness.md)를 참고한다. 범위별 PR은 merge 전까지 main 완료로 표시하지 않는다.

지원 월마감 경로의 Freeze 범위와 검증 책임은 [핵심 월마감 검증 경계](core-accounting-freeze.md)에 기록한다.

## 세무자료 원천 확장 이력

- 병합된 기준에는 등록·정정과 AI 검증 이력(#152·#153), 자산 취득·상각·대사와 지원 범위(#156·#157), 세무 거래별 명세와 보완 안내(#159)가 포함된다.
- AR/AP 초안과 지급 근거는 #161·#162에서 병합했다. 이번 변경은 v0.2.7의 재고·원가 이후 세무 확장 순서에서 사용자 요청에 따라 자산과 장부 검토자료 준비를 앞당긴다. 후속 배분이 남은 정산의 취소와 복합 재배분은 별도 정정 정책이 필요하다. 자체 보조원장으로 확인된 재고 근거는 개인·법인 장부 검토에 연결한다. 원가 배부 근거는 후속이다.
- 실제 고객 Pilot, 세무사 검토, 운영 복구 목표 실측 및 출시 승인은 별도다. 핵심 기능 동결 후 테스트와 코드를 정리하고 최종 출시 검증을 수행한다.

## 세무 검토자료의 은행·카드 근거

[세무자료 인계 절차](../accounting/tax-preparation-handoff.md)에 따라 등록된 은행·카드 원천의 현재 대사 상태를 검토한다.
기간 종료 당시의 대사 상태 복원, 미등록 거래 추정, 자동 대사 및 신고 판정은 지원하지 않는다.
합성자료 검증 범위는 PostgreSQL의 test_tax_reconciliation.py와 test_bank_card_golden.py, 화면 요청 모델의 tax-review.test.ts에서 관리한다.
실제 고객·세무사 검증과 운영 승인은 별도다. 원가 배부 근거는 원가 보조부와 월마감 대사를 구현한 뒤 확장한다.
