# 회계 DB와 파일의 일관 복구

로드맵 [#83](https://github.com/chaehun0i/ai-accounting-office/issues/83) · 초기 설계 근거는 v0.2.6 「인프라_CICD_운영_관측」 복구 계약

## 복구 기준

백업은 PostgreSQL 읽기 전용 REPEATABLE READ 트랜잭션에서 snapshot을 내보낸다. DB 행 검증, 테이블별 지문, 파일 참조와 pg_dump가 동일 snapshot을 사용한다. 파일은 당시 AVAILABLE 또는 RETAINED인 DB 참조만 복사하며 회사 키, 바이트 크기와 SHA-256을 확인한다. 커밋 후 새로 생성된 파일은 이전 snapshot에 포함되지 않는다. 복사 시점에 필요한 파일이 사라지거나 변경되면 백업 전체를 실패 처리한다. 파일 전용 고아 후보 수는 백업 실행 시 관측한 값으로, 동시에 쓰는 파일도 포함될 수 있다. 정지 상태에서 원인을 조사하고 자동 삭제를 수행하지 않는다. 백업과 schema migration은 따로 실행한다. [PostgreSQL pg_dump snapshot 옵션](https://www.postgresql.org/docs/current/app-pgdump.html)

## 운영 절차

Compose PostgreSQL 컨테이너와 그 DB가 실제 사용하는 호스트 LOCAL Storage를 지정한다. Docker와 DB 전체 읽기 권한은 지정된 복구 운영자만 사용한다. 파일에는 모든 회사의 회계 자료와 인증 관련 DB 행이 포함된다. 운영자 전용 ACL 및 암호화된 위치를 준비하고, manifest receipt를 번들과 별도의 신뢰된 변경 불가 기록에 보관한다. 번들 경로는 다른 프로세스나 사용자가 수정할 수 없어야 한다. SHA-256 receipt는 자체적으로 서명되지 않으므로 출처가 검증된 번들만 복원한다.

저장소 루트에서 백엔드 가상환경의 Python으로 실행한다. 아래 명령의 컨테이너 이름과 경로는 환경에 맞게 교체한다.

```text
python scripts/accounting_recovery.py backup --container SOURCE --database DB --storage SOURCE_STORE --output NEW_BUNDLE
python scripts/accounting_recovery.py verify --bundle NEW_BUNDLE --manifest-sha256 TRUSTED_RECEIPT
python scripts/accounting_recovery.py restore --container ISOLATED --bundle NEW_BUNDLE --manifest-sha256 TRUSTED_RECEIPT --output NEW_RESTORE
```

복원 서버에는 동일 PostgreSQL 주요 버전의 격리 컨테이너와 별도 데이터 볼륨을 준비한다. 로컬에서는 포트를 loopback으로만 공개하고 운영 애플리케이션과 연결하지 않는다. 스크립트가 원본 클러스터 식별자 일치를 차단하고 매번 새 DB를 생성한다. 복원은 단일 트랜잭션이며 원본 권한과 ownership은 가져오지 않는다. 필요 시 격리된 DB와 객체 경로를 가리키는 앱을 띄워 대상 회사별 승인본과 증빙 접근을 검증한다. 실제 복구 인계 시 운영 권한을 별도로 검토한다.

성공은 백업 manifest와 검증된 receipt, 또는 복원 경로의 recovery-report.json으로 확인한다. 보고서에는 DB와 파일 대사, 전표 균형, 증빙 파일 참조, 승인된 세트의 Export 원천과 역사적 승인 연결에 대한 검증 결과 및 건수를 기록한다. 오류는 비정상 종료 및 FAILED 메시지로 확인한다. 중단 시 .partial 디렉터리, 미완성 결과 또는 검증되지 않은 격리 DB가 남을 수 있다. 운영 DB·Storage로 연결하지 말고 격리 환경을 보존해 원인을 조사한 뒤 새 경로에서 재실행한다. 폐기 시 이번 실행의 경로와 DB 이름을 확인하고 격리 전용 컨테이너·볼륨을 정리한다. 원본을 되돌리는 작업은 필요하지 않다.

## 월간 훈련 기록

월 1회 운영 스케줄에서 검증 대상 번들과 별도 보관한 receipt를 선택한다. 운영자 전용 ACL을 적용한 로컬 `OPERATIONS_DB`와 원본 Storage 및 번들과 겹치지 않는 격리 전용 디렉터리를 준비한다. 컨테이너는 복원 전용 클러스터를 지정한다. 스케줄러가 동일 요청을 재전송할 때는 UUID를 재사용하고, 새 실행마다 새 UUID를 부여한다.

```text
python scripts/accounting_recovery_drill.py run --request-id UUID --container ISOLATED --bundle BUNDLE --manifest-sha256 RECEIPT --source-storage SOURCE_STORE --isolated-root ISOLATED_DIRECTORY
python scripts/accounting_recovery_drill.py history
python scripts/accounting_recovery_drill.py readiness
python scripts/accounting_recovery_drill.py assessments
```

동일 운영 DB에서 한 번에 하나의 훈련만 실행한다. 실패, 중단 또는 확인 불충분을 재시도할 때는 새 UUID와 같은 receipt 및 `--retry-of DRILL_ID`를 지정한다. 강제 종료 뒤 RUNNING이 남으면 운영자가 프로세스와 복원 자식 작업이 모두 종료되었음을 확인한 후에만 `record-interruption --id DRILL_ID --process-stopped`로 기록한다. 자동 잠금 해제는 수행하지 않는다.

복원 결과에는 POSTED 전표, 승인 이력, Report Artifact와 연결 파일이 모두 있어야 대표 회계 훈련으로 인정된다. 결과가 정상 복원이어도 이 표본이 부족하면 INSUFFICIENT다. 운영 DB에는 receipt와 집계 건수, 실행 시각, 제한된 실패 코드가 남는다. DB URL, 회사 식별자, 파일 경로와 원문은 포함하지 않는다. 운영자 OS 권한으로만 조회한다.

정책 `accounting-recovery-monthly-v1`은 UTC 달력 월 기준 최신 실행이 VERIFIED일 때 DRILL_READY를 기록한다. 이전 달 결과는 STALE로, 미실행·실패·중단·검증 불충분은 각 상태로 표시한다. 이 판정은 훈련 증빙의 준비성을 나타낸다. PITR/WAL, 오프사이트 보존 및 실제 운영 RPO/RTO는 별도 증거가 필요하다.

복구 장애 ID와 장애 탐지 이후에 시작한 검증 완료 훈련 ID를 `handoff --incident INCIDENT_ID --drill DRILL_ID`로 연결한다. 기존 운영 CLI에서 이력을 확인한다. 장애 종료 전에는 해당 복구 신호, 운영자 확인, 현재 READY 점검 및 연결한 훈련 증거가 필요하다.

- 백업 시작·완료, snapshot 시각, 모의 장애 기준 시각, 복원 시작·종료, 최종 사용자 검증 종료
- receipt, 원천 DB 버전·migration, 대상 격리 환경, 회사·마감기간·POSTED·승인·증빙·Artifact 건수
- 실패 또는 재시도 내역, RPO·RTO 비교, 독립 운영 검토 결과
- RPO는 장애 기준 시각부터 최신 검증된 복구 시점까지, RTO는 장애 발생부터 사용자 접근 검증까지 측정한다. CLI의 snapshot_age_seconds_at_restore 및 duration_seconds는 로컬 훈련의 참고값이다.
- 운영 목표는 RPO 15분 이하, RTO 4시간 이하 및 월간 훈련이다. 운영 PITR/WAL, 스케줄과 알림, 오프사이트 보존, 운영 권한 및 실제 환경에서의 RPO/RTO 실측과 서명은 별도로 필요하다.

## 집중 검증 재현

DB를 새로 생성하고 이름을 accounting_recovery_drill로 시작해 _test로 끝나게 한다. 복원용 PostgreSQL은 별도의 새 클러스터를 시작한다. 백엔드 디렉터리에서 TEST_POSTGRES_URL을 테스트 DB로 설정하고 ACCOUNTING_RECOVERY_SOURCE_CONTAINER와 ACCOUNTING_RECOVERY_TARGET_CONTAINER에 해당 컨테이너 이름을 지정한다. URL에는 비밀번호가 있을 수 있으므로 로그와 보고서에 출력하지 않는다.

```text
python -m pytest --require-postgres -q -s tests/integration/recovery_drill.py::test_recovery_drill
```

훈련은 기존 회계 통합 fixture로 POSTED 전표, CLOSED 기간, 독립 승인된 제표 세트와 Export를 생성한다. 별도 회사의 증빙을 추가하고 두 회사의 파일을 함께 복구한다. 참조 누락·손상, 신뢰되지 않은 receipt, 원본 클러스터 복원 시도, 기존 출력 위치 재사용을 차단하는지도 확인한다. 파일과 DB는 격리 환경에 남겨 검증하며 훈련 전용 환경의 애플리케이션 데이터는 재사용하지 않는다.

별도의 새 테스트 DB로 TEST_POSTGRES_URL을 바꾼 다음 같은 파일의 test_snapshot_excludes_later_storage_registration을 실행한다. DB snapshot 이후 다른 연결에서 등록한 객체가 원천 DB에는 남고 백업과 복원에는 포함되지 않는지 검증한다.

2026-12-01 로컬 PostgreSQL 17 훈련 2건 통과. 전체 경로에서 회사 2개, CLOSED 기간 3개, POSTED 전표 8건, 제표 세트 승인 1건, 증빙 1건, Report Artifact 10건과 파일 11개를 대조했다. 모의 복원 시작 시점의 snapshot age는 20.53초, 격리 복원과 CLI 검증은 8.26초였다. 각각 목표 15분과 4시간 이내인 로컬 참고값이며 운영 장애 기준 RPO/RTO와 서비스 인계 시간은 아직 측정하지 않았다.

환경변수 OPERATIONS_DB를 공유하면 backup·verify·restore의 성공 및 실패가 [운영 장애 이력](incident-response.md)에 기록된다. 이벤트에는 백업 경로·해시·DB 주소를 저장하지 않는다.

관리형 훈련 검증은 [#145](https://github.com/chaehun0i/ai-accounting-office/issues/145)에서 추적한다. 로컬 격리 복원에서 회사 2개, POSTED 전표 8건, 승인 이력 1건, Report Artifact 10건과 연결 파일 11개를 대사했다. 관리형 경로의 격리 복원·CLI 검증은 한 실행에서 11.31초였다. 동일 요청 재실행, 원본 클러스터 차단, 새 요청의 실패 재시도 및 장애 증빙 연결 후 종료를 검증했다.
