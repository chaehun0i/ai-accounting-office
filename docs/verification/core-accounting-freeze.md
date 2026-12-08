# 핵심 월마감 기능 Freeze와 검증 경계

[작업 이슈 #143](https://github.com/chaehun0i/ai-accounting-office/issues/143) · [로드맵 #83](https://github.com/chaehun0i/ai-accounting-office/issues/83)

## 범위

기준 main은 `0ed7aa8e3e9e2c40d5f26924bda48eb2ba112618`이다. 로컬 v0.2.6 설계 정본의 Implementation DoD, 회계 오류·멱등성·동시성 계약, 재무제표 완전세트와 Approval/RBAC 계약을 대조했다. 지원되는 월마감 경로에서 기능 추가를 먼저 요구하는 P0/P1 결함은 확인하지 못했다. #142의 화면·API 인계는 병합됐고 #141의 기능 완료 조건은 충족했다. 이 판단의 범위는 현재 지원되는 월마감과 내부 승인본이다.

## 검증 책임

| 계약 | 유지하는 테스트 |
| --- | --- |
| 전표 승인 분리, POSTED 불변, 차대변 균형, Decimal, GL/TB | journal_flow, journal_security, journal_rules |
| 부분정산, AR/AP 잔액 및 대사 | finance_flow |
| 준비 차단, 기간 잠금, 마감 원천·독립 승인, 동시 기표·마감 | closing_workflow, closing_concurrency, journal_security |
| 관계형 제약과 회사 격리 | 기존 DB foundation·migration·권한 검증, 제표와 Report Center 테스트의 회사 범위 검사 |
| CLOSED 제표 원천, 비교·CF·SCE·Notes 대사 | financial_statements, cash_flow, comparative_statements, equity_statement |
| 전체 세트 승인과 내보내기 정합성 | equity_statement의 statement_set_journey와 별도 연결 승인 경쟁 테스트 |
| 유형별 보고서 생성·재시도·다운로드 | report_center |
| 회사·기간·revision 인계와 이전 응답 차단 | 프런트엔드 accounting-journey, request-scope, closing-submission, statement-set |

월마감 성공의 생성 → 제출 → 독립 승인 → 마감 준비 코드는 closing_steps로 통합했다. BS/IS·CF·Notes·Report Center·Agent의 공통 POSTED 및 CLOSED 설정은 reporting_setup에서 사용한다. 각 테스트는 트랜잭션 격리와 기존 assertion을 유지한다. 차단·경합·재개·보고 파일 형식 등의 독립 검증을 삭제하지 않았다. 운영 코드나 경제적 결과 fixture의 변경은 없다.

## 빠른 검증

전용 PostgreSQL URL을 설정한 뒤 backend에서 실행한다. 장기 2025 검증은 같은 모듈에 유지하고 최종 Gate에서 실행한다.

```text
python -m pytest --require-postgres -q -k "not 2025_monthly_close_history" tests/integration/test_journal_flow.py tests/integration/test_journal_security.py tests/integration/test_finance_flow.py tests/integration/test_closing_workflow.py tests/integration/test_closing_concurrency.py tests/integration/test_financial_statements.py tests/integration/test_cash_flow_direct_events.py tests/integration/test_cash_flow_indirect.py tests/integration/test_cash_flow_policy_disclosure.py tests/integration/test_cash_flow_snapshot.py tests/integration/test_equity_statement.py tests/integration/test_report_center.py tests/integration/test_comparative_statements.py
```

frontend에서 인계와 이전 응답 격리를 확인한다.

```text
node --experimental-strip-types --test tests/accounting-journey.test.ts tests/request-scope.test.ts tests/closing-submission.test.ts tests/statement-set.test.ts
```

로컬 집중 검증에서 PostgreSQL 48건, 백엔드 unit·contract 16건, 프런트엔드 8건이 통과했다. Ruff와 TypeScript 검사도 통과했다.

연말 #112 정책 승인 및 물리적 손익 대체, 운영 #139 훈련·실측, 고객 Pilot과 전체 Release Gate는 별도 진행한다.
