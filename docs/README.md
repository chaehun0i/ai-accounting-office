# 문서 읽기 안내

문서는 `accounting/`(회계·재무 계약), `onboarding/`(온보딩·자료 수집), `platform/`(인증·DB·Agent 기반), `guides/`(사용자 안내), `verification/`(당시 검증 기록)으로 나눴습니다. 이 파일과 아키텍처·환경·약어·개발 인수인계 문서는 `docs/`에 둡니다. Drive 복사 설계 정본은 별도 로컬 읽기 전용 폴더이며 Git에 포함하지 않습니다.

설계 기준은 로컬 `AI_Accounting_Office_v0.2.7_통합설계_정본`입니다. 구현은 GitHub main과 [제품 지원표](verification/product-capabilities.md), [아키텍처](architecture.md)를 대조합니다. 검증 문서의 과거 SHA와 테스트 수치는 당시 기록입니다.

- [재고 수불·평가·월마감 인계](accounting/inventory.md)
- [고정자산 등록·상각·월말 명세 API](accounting/fixed-asset-depreciation-rules.md) → [월마감 검사](accounting/period-closing.md) → [세무 검토자료 인계](accounting/tax-preparation-handoff.md)
- [회계 Pilot](verification/accounting-pilot-workflow.md) · [복구 훈련](platform/accounting-recovery.md) · [장애 대응](platform/incident-response.md)

[잔여 제품 로드맵 Issue #83](https://github.com/chaehun0i/ai-accounting-office/issues/83)은 구현 순서와 미완료 범위를 추적합니다. Issue에 적힌 목표는 병합된 기능으로 간주하지 않으며, 각 단계의 실제 상태는 해당 PR과 최신 `main`을 확인합니다.

현재 사용자 경로: [업무 메뉴와 화면별 다음 작업](guides/page-navigation.md), [온보딩과 기초자료 이관](onboarding/onboarding-data-exchange.md#완료-후-기초자료-이관), [거래의 AI 전표 제안](guides/page-navigation.md#거래의-ai-전표-제안), [월마감](accounting/period-closing.md), [재무제표](accounting/financial-statements.md), [Report Center](accounting/report-periods.md#report-center-v1-사용자-경로). `AI 회계팀` 화면은 현재 기간 선택 → 질문 → 읽기 전용 Closing/BS·IS Tool → 답변·금액·근거 확인을 제공합니다. 거래 화면의 AI 전표 제안은 별도 사람 검토를 거쳐 전표 **초안**까지만 만듭니다.

MCP는 회계 Agent 자체가 아니라 동일한 허용 Tool Registry를 외부 AI 호스트에 제공하는 연결 규격입니다. 인증된 **로컬 stdio MCP**의 실행 방법과 권한 경계는 [Agent Runtime](platform/agent-runtime.md#로컬-mcp)을 확인하세요. 원격 HTTP 연결과 역할별 협업의 지원 상태는 관련 PR과 최신 `main`을 확인하세요.

회계·재무 계약: [회계 마스터](accounting/accounting-master.md), [관리차원](accounting/accounting-dimensions.md), [거래·전표·원장](accounting/transaction-journal-ledger.md), [채권·채무](accounting/finance-subledger.md), [업무문서](accounting/business-documents.md), [은행·카드 대사](accounting/bank-card-reconciliation.md).

데이터와 기반: [인증·회사](platform/identity-company.md), [팀 접근 관리](platform/identity-company.md#팀-접근-검토), [증빙·가져오기](onboarding/storage-evidence-intake.md), [확정 가져오기 거래 승격](onboarding/import-transaction-promotion.md), [온보딩](onboarding/onboarding-data-exchange.md), [DB 기반](platform/database-foundation.md), [환경 설정](environment.md), [약어](abbreviations.md).

`*-verification.md`, `verification*.md`, 초기 시연·구현 초안 문서는 재현 가능한 **당시 검증 이력**입니다. 해당 파일의 과거 head·기능 제외 문구는 지금 main의 기능 부재를 뜻하지 않습니다. 이력을 덮어써 성공 수치나 기준선을 소급 변경하지 않습니다.

PR #18 이후의 오류·코드 정리 결과는 [검증 기록](verification/post-merge-quality.md)에 있습니다.
저장소 전반의 정적·테스트 점검과 보수적 정리 범위는 [코드·테스트 정리 기록](verification/codebase-audit.md)에 있습니다.
PostgreSQL CI 분할 실행과 migration 테스트 축소 기준은 [PostgreSQL CI와 테스트 정리](verification/postgresql-ci.md)에 있습니다.

진행 중인 [PR #121](https://github.com/chaehun0i/ai-accounting-office/pull/121)의 [회계 Agent 비교 재무제표 검토](accounting/agent-comparison-review.md)는 당기·전기 선택 → 결정론적 비교 readiness → 근거·감사 이력 → 기존 독립 승인 화면 인계 경로를 설명합니다. 병합 여부는 PR 상태를 확인합니다.

최신 지원 범위와 테스트 증거, 실제 고객 Pilot·출시 조건은 [제품 검증과 릴리즈 준비도](verification/release-readiness.md)에서 확인합니다.

배포 상태 확인은 [서비스 생존과 회계 DB 준비 상태](platform/service-readiness.md)의 `/health`·`/ready` 계약을 사용합니다. 운영 출시 승인과 구분합니다.

기존 구현과 앞으로의 개발·운영 조건은 [제품 지원 범위와 잔여 완료 조건](verification/product-capabilities.md)에서 구분합니다.

SCE의 현재 대사 기준·원천 전표·차단 해결 흐름과 손익 대체 잔여 계약은 [자본변동 대사 작업함](accounting/equity-reconciliation-workflow.md)을 참고하세요. #112의 물리적 hard-close 지원 완료를 뜻하지 않습니다.

SCE의 계산 대사 이후 [독립 검토·승인·Export](accounting/equity-review-export.md)는 별도 승인 이력으로 관리합니다. Notes 및 전체 제표 세트 승인과 구분합니다.

다섯 제표의 정확한 원천 조합을 고정하는 [재무제표 전체 세트 승인](accounting/statement-set-approval.md)은 개별 제표 승인과 구분되며 승인본을 기존 Report Center에서 내보냅니다.

SCE의 [배당 원천 선택·부분 지급 연결](accounting/dividend-source-workflow.md)은 검증된 전표와 CF 원천을 선택하고 중복·초과·stale 지급을 차단합니다. 물리적 손익마감 제한은 유지합니다.

운영자는 [운영 관측과 장애 대응](platform/incident-response.md)에서 상태 관측, 알림 확인, 복구 및 정상화 검증 절차를 확인할 수 있습니다.
