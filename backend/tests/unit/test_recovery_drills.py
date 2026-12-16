# 복구 훈련의 검증 근거가 준비성 판정과 장애 인계에 반영되는지 확인한다.
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.core.recovery_drills import RecoveryDrills

RECEIPT = "a" * 64


def verification(**changes):
    return {
        "status": "VERIFIED",
        "manifest_sha256": RECEIPT,
        "snapshot_at": (datetime.now(UTC) - timedelta(seconds=1)).isoformat(),
        "duration_seconds": 1.5,
        "posted_journals": 2,
        "approved_set_events": 1,
        "report_artifacts": 1,
        "storage_objects": 1,
        **changes,
    }


def test_readiness_and_incident_handoff(tmp_path, monkeypatch):
    store = RecoveryDrills(tmp_path / "ops.db")
    assert store.readiness()["status"] == "NOT_RUN"
    failed, _ = store.start(str(uuid4()), RECEIPT, None)
    store.finish(failed, failure="RECOVERY_VALIDATION_REJECTED")
    assert store.readiness()["status"] == "FAILED"
    incident = store.inspect()["incidents"][0]["id"]
    with pytest.raises(ValueError, match="verified drill"):
        store.handoff(incident, failed)

    drill, _ = store.start(str(uuid4()), RECEIPT, failed)
    assert store.finish(drill, report=verification())["status"] == "VERIFIED"
    store.respond(incident, "acknowledged")
    store.probe("READY")
    with pytest.raises(ValueError, match="drill evidence"):
        store.respond(incident, "closed")
    store.handoff(incident, drill)
    store.handoff(incident, drill)
    store.respond(incident, "closed")
    assert store.inspect()["incidents"][0]["recovery_drill_ids"] == [drill]
    assert sum(e["transition"] == "DRILL_LINKED" for e in store.inspect()["events"]) == 1
    assert store.readiness()["status"] == "DRILL_READY"
    assert store.readiness()["production_recovery"] == "NOT_VERIFIED"
    future = (datetime.now(UTC) + timedelta(days=32)).timestamp()
    monkeypatch.setattr("app.core.recovery_drills.time", lambda: future)
    assert store.readiness()["status"] == "STALE"


def test_replay_and_concurrent_requests(tmp_path):
    store = RecoveryDrills(tmp_path / "ops.db")
    key = str(uuid4())
    store.readiness()
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _: store.start(key, RECEIPT, None), range(2)))
    assert sorted(outcomes) == [(1, False), (1, True)]
    with pytest.raises(ValueError, match="already running"):
        store.start(str(uuid4()), RECEIPT, None)
    with pytest.raises(ValueError, match="different evidence"):
        store.start(key, "b" * 64, None)
    store.finish(1, failure="OPERATOR_INTERRUPTED", interrupted=True)
    assert store.readiness()["status"] == "INTERRUPTED"
    next_id, _ = store.start(str(uuid4()), RECEIPT, 1)
    store.finish(next_id, report=verification(approved_set_events=0))
    assert store.readiness()["status"] == "INSUFFICIENT"


def test_event_write_failure_rolls_back_drill_result(tmp_path, monkeypatch):
    store = RecoveryDrills(tmp_path / "ops.db")
    drill, _ = store.start(str(uuid4()), RECEIPT, None)

    def unavailable(*_args):
        raise OSError("write failed")

    with monkeypatch.context() as scope:
        scope.setattr(store, "_event", unavailable)
        with pytest.raises(OSError, match="write failed"):
            store.finish(drill, report=verification())
    assert store.runs(drill)[0]["status"] == "RUNNING"
    store.finish(drill, report=verification())
    assert store.readiness()["status"] == "DRILL_READY"
    assert store.assessments()[0]["drill_id"] == drill
