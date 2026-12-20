# 고정자산 취득과 정액법 상각·월말 대사

## 운영 순서

기존 DB는 백엔드에서 `alembic upgrade head`로 042를 적용하고 `python -m app.companies.infrastructure.seed`로 권한을 동기화한다. 회사 권한을 확인한 뒤 `/fixed-assets`로 이동한다.

1. 회사와 월을 선택한다. 자산 관리 권한(`asset.manage`)으로 자산·누계액·비용 계정과 내용연수, 상각 개시 기준을 지정한다.
2. 열린 회계기간에 기표된 취득 거래의 증빙과 기표 전표를 확인한다. 취득원가와 자산 계정 순차변액을 대조하고 사용개시일과 잔존가치를 입력한다. 한 전표에 여러 자산을 분할 등록하는 경로는 지원하지 않는다. 등록 시 취득 전표를 다시 만들지 않는다.
3. 회계 담당자(`asset.depreciation.run`)가 월말 기준으로 정액법 상각을 실행한다. Decimal 누적 계산은 취득월 전액·익월 개시·첫 달 일할과 잔존가치 한도를 반영한다. 같은 요청 재시도에는 동일한 멱등 키를 사용한다.
4. 생성된 초안을 전표 화면에서 제출하고 다른 승인자의 검토와 기표를 거친다. 초안 금액은 기표 누계에 포함하지 않는다. 원천이 역분개되거나 이전 월 상각이 미결이면 전표 상태와 원천을 먼저 확인한다.
5. 월말 대사에서 자산별 취득원가와 기표 누계, 장부가액을 확인하고 계정별 GL 차이를 검토한다. 같은 계정에 미등록 자산이 있으면 차이가 발생할 수 있다. 월마감에서는 자산이 있는 회사에 검토 경고를 제공한다.
6. 마감 후 대사가 일치하면 XLSX·PDF·CSV 명세를 내려받는다. 조회 당시 digest가 달라졌다면 다시 조회한다. 세무 검토 화면에서도 월별 명세로 이동할 수 있다.

## API 사용 순서

인증된 요청에 회사 헤더 `X-Company-ID`를 지정한다. POST에는 기존 CSRF 검증과 `Idempotency-Key`를 적용한다.

| 요청 | 확인할 원천과 결과 |
| --- | --- |
| GET·POST `/fixed-assets/policies` | 적용일, 월할·일할 방식과 취득월 처리 기준 |
| GET·POST `/fixed-assets` | 등록할 때 취득 전표의 버전을 `expected_version`으로 전달 |
| GET `/fixed-assets/reconciliation/{period_id}` | 상각 실행 전 대장과 월별 차이 조회 |
| POST `/depreciation-runs` | 기간 버전과 대장 digest를 `expected_version`, `expected_digest`로 전달 |
| GET `/depreciation-runs/{resource_id}` | 실행 결과와 상각 전표 연결 확인 |
| GET `/fixed-assets/reconciliation/{period_id}/download` | `expected_digest`에는 대장 digest 대신 대사 응답의 `report_digest` 사용. `format`은 XLSX·PDF·CSV 중 선택 |

다운로드에는 `asset.read`, `ledger.read`, `report.export` 권한이 모두 필요하다. 세무 화면의 `GET /tax/periods/{period_id}/asset-periods`에는 세무 기간 ID를 사용하고, 자산 대사에는 연결된 회계 기간 ID를 사용한다.

## 검증

회사 범위의 `/fixed-assets/policies`, `/fixed-assets`, `/depreciation-runs`에서 정책과 대장, 상각 실행을 관리한다. `/fixed-assets/reconciliation/{period_id}`와 그 하위 `/download`는 조회와 다운로드 권한을 서버에서 확인한다. 명세는 요청 시 렌더링하며 별도 보관본이나 세무 승인본을 생성하지 않는다.

전용 테스트 DB에서 `python -m pytest --require-postgres tests/unit/test_asset_depreciation_rules.py tests/integration/test_asset_register.py`로 계산과 등록 경쟁, 승인·기표, 월말 대사 및 명세 출력을 확인한다.

## 후속 로드맵

v0.2.7의 첫 범위는 취득부터 월말 대사까지다. 처분·손상·부분처분은 안정화 후 별도 계약으로 진행한다. 회계상 상각액의 세법상 인정 여부는 판정하지 않는다. 자산 취득·상각과 AR/AP 지급 근거는 [세무 검토자료](tax-preparation-handoff.md)에 연결한다. 확정 정산의 재배분과 재고·원가는 별도 확장 범위다.
