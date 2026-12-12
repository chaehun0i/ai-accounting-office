# 운영 관측과 장애 대응

관련 마일스톤 [#139](https://github.com/chaehun0i/ai-accounting-office/issues/139) · 상위 로드맵 [#83](https://github.com/chaehun0i/ai-accounting-office/issues/83)

## 설정

운영자 전용 로컬 디렉터리를 만들고 백엔드·복구 명령·운영 CLI가 동일한 절대 경로의 OPERATIONS_DB를 사용하도록 설정한다. 디렉터리와 SQLite 파일 및 저널은 운영 계정과 백엔드 실행 계정만 접근할 수 있도록 OS 권한으로 제한한다. Windows에서는 디렉터리 ACL로 적용한다. 공용 디렉터리, 네트워크 파일시스템, 백업 묶음 내부 경로는 사용하지 않는다. 회계 DB·회사 RBAC·브라우저에 운영 상태 조회 권한을 부여하지 않는다.

Compose에서 켜려면 .env에 OPERATIONS_DB=/app/operations/operations.sqlite3을 지정한다. Compose의 operations_data 볼륨은 증빙·회계 DB 볼륨과 분리되어 있다. CLI는 백엔드 컨테이너에서 실행하거나, API 프로세스가 중단된 동안 같은 볼륨을 붙인 일회용 backend 서비스 컨테이너에서 실행한다. 이 경우 --host backend를 사용한다. 호스트에서 실행하는 복구 스크립트와 CLI를 연결할 때는 공통으로 접근 가능한 운영 전용 로컬 경로를 설정한다. Compose의 기본 named volume과 호스트 파일은 자동으로 연결되지 않는다.

## 탐지와 알림

저장소가 설정된 백엔드는 서버가 등록한 경로 템플릿, 상태 코드, 처리 지연, 요청 ID와 UUID correlation ID로 구조화 로그를 남긴다. 경로 인자, 쿼리, 본문, 회사 식별자, 토큰 및 SQL은 수집하지 않는다. 유효한 correlation ID가 없으면 서버 요청 ID를 사용한다. 4xx는 요청 차단으로 집계하고, 5xx와 Report Center가 명시적으로 반환한 FAILED는 실패로 집계한다. 로그·저장소 오류는 회계 명령 결과와 별개다.

외부 점검은 기존 /ready를 사용한다. 이 명령을 별도 운영 프로세스로 실행한다. /ready를 호출하는 Compose healthcheck는 운영 알림 프로세스의 실행을 대신하지 않는다.

```text
python -m app.operations_cli watch --interval 15 --after 0
python -m app.operations_cli status
python -m app.operations_cli probe
```

운영자 inbox와 watch 표준 출력은 같은 영속 이벤트를 사용한다. OPENED와 REOPENED가 알림이며 사건 ID로 확인한다. 같은 장애가 이어지면 마지막 탐지 시간만 갱신한다. watch를 재시작할 때 마지막 처리 이벤트 ID를 --after로 넘긴다. 외부 이메일·메신저·Pager 전송은 설정 범위에 없다. 최근 60초의 요청 수·실패·차단·평균/최대 지연을 경로별로 표시한다. 샘플은 probe 실행 시 최근 한 시간만 남기며, 장애와 조치 이력은 보존한다.

## 확인·대응·종료

| 장애 | 조치와 정상화 기준 |
| --- | --- |
| DATABASE_UNAVAILABLE / SERVICE_UNREACHABLE | 프로세스·네트워크·DB 접속과 [서비스 준비 상태](service-readiness.md)를 확인한다. READY 점검으로 정상화를 확인한다. |
| MIGRATION_MISMATCH / MIGRATION_UNAVAILABLE | 배포 코드의 Alembic head와 DB revision을 운영 환경에서 읽기 전용으로 비교한다. 승인된 배포 절차에 따라 조치한 뒤 READY를 확인한다. |
| API_FAILURES | 60초 동안 실패가 3회 이상이면 열린다. 영향 경로의 집계와 요청 ID로 로그를 확인한다. READY와 장애 이후 성공 트래픽이 있고 최근 60초 동안 실패가 없을 때 복구 상태로 전환한다. 영향 업무의 실제 재검증은 운영자가 수행한다. |
| RECOVERY_BACKUP / RECOVERY_VERIFY / RECOVERY_RESTORE / RECOVERY_DRILL | [일관 백업과 격리 복원](accounting-recovery.md)에 따라 같은 작업의 해시·경로·원천 정합성을 재검증한다. 동일 종류의 작업이 성공하면 장애 조건을 해제한다. 종료 전 장애 탐지 이후 시작된 검증 완료 훈련을 증빙으로 연결한다. |

```text
python -m app.operations_cli ack INCIDENT_ID
python -m app.operations_cli close INCIDENT_ID
python -m app.operations_cli status
```

종료는 운영자 확인, 장애별 복구 신호와 새 READY 점검을 요구한다. 정상화 뒤 다시 실패하고 아직 미종료 상태면 기존 사건을 다시 열고 새 확인을 요구한다. 종료된 장애가 재발하면 새 사건에 기록한다. 시각은 UTC Unix time으로 저장한다. 운영자는 장애 ID, 영향 경로, 요청 ID, 수행한 검증과 교대 인계 내용을 승인된 조직의 운영 기록에 남긴다.

이 도구는 서비스 관측, 격리 복원 훈련 증빙 및 사람의 장애 대응을 기록한다. 운영 PITR/WAL, 오프사이트 보존, 실제 RPO/RTO 실측, 고객 Pilot 및 출시 승인은 별도로 관리한다.

## 집중 검증

전용 PostgreSQL과 실제 HTTP readiness 점검으로 정상 → DB 연결 실패 → 반복 알림 억제 → 운영 확인 → migration 불일치 분리 → READY → 종료를 검증했다. 운영 DB를 중단하지 않고 존재하지 않는 테스트 DB 연결을 사용했다. 잘못된 경로로 backup·verify·restore CLI를 실행해 각 실패 이벤트와 알림을 확인했다. 직접 관련 테스트 12건과 아키텍처 계약 26건을 통과했다. Compose는 설정 검증만 수행했다.
