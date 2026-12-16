# 관측 실패가 실제 업무 결과를 바꾸거나 민감정보를 노출하지 않는지 검증한다.
import json
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from app.core import operations
from app.core.operations import Operations
from app.main import RequestIdMiddleware


def test_request_observations_are_safe_and_fail_without_affecting_http(
    tmp_path, caplog, monkeypatch
):
    monkeypatch.setattr(operations.logger, "propagate", True)
    store = Operations(tmp_path / "ops.db")
    app = FastAPI()
    app.add_middleware(RequestIdMiddleware, operations=store)

    @app.post("/commands/{resource}")
    def command(request: Request, resource: str):
        if resource == "blocked":
            raise HTTPException(409)
        request.state.operations_command_failed = resource == "failed"
        return {"ok": resource != "failed"}

    trace = "12345678-1234-4000-8000-123456789abc"
    with caplog.at_level(logging.INFO, logger=operations.logger.name), TestClient(app) as client:
        response = client.post(
            "/commands/private-identifying-data?password=secret",
            headers={"X-Correlation-ID": trace, "Authorization": "Bearer secret"},
            json={"evidence": "private-evidence"},
        )
        assert response.headers["X-Correlation-ID"] == trace
        blocked = client.post("/commands/blocked", headers={"X-Correlation-ID": "private"})
        assert blocked.headers["X-Correlation-ID"] == blocked.headers["X-Request-ID"]
        assert blocked.status_code == 409
        for _ in range(4):
            failed = client.post("/commands/failed")
            assert failed.status_code == 200 and not failed.json()["ok"]
        current = store.inspect()
        assert len(current["events"]) == 1
        assert current["events"][0]["code"] == "API_FAILURES"
        assert current["incidents"][0]["closed"] is None
        assert current["last_60s"][0]["requests"] == 6
        assert current["last_60s"][0]["failures"] == 4
        assert current["last_60s"][0]["blocked"] == 1
        assert "/commands/{resource}" in caplog.text
        for secret in ("private-identifying-data", "secret", "private-evidence"):
            assert secret not in caplog.text
            assert secret not in json.dumps(current)
        store.path = tmp_path / "missing-parent" / "ops.db"
        assert client.post("/commands/ok").json() == {"ok": True}
        assert client.post("/commands/blocked").status_code == 409
        assert "operations_store_unavailable" in caplog.text


def test_incident_recovery_and_duplicate_suppression(tmp_path, monkeypatch):
    now = 1000.0
    monkeypatch.setattr(operations, "time", lambda: now)
    store = Operations(tmp_path / "ops.db")
    store.probe("DATABASE_UNAVAILABLE", started=now)
    store.probe("DATABASE_UNAVAILABLE", started=now)
    store.probe("READY", started=now - 1)
    store.respond(1, "acknowledged")
    with pytest.raises(ValueError, match="verified recovery"):
        store.respond(1, "closed")
    now += 1
    store.probe("MIGRATION_MISMATCH")
    assert len(store.inspect()["incidents"]) == 2
    now += 1
    store.probe("READY")
    store.respond(1, "closed")
    store.respond(1, "closed")
    events = store.inspect()["events"]
    assert [e["transition"] for e in events if e["incident_id"] == 1] == [
        "OPENED",
        "ACKNOWLEDGED",
        "RECOVERED",
        "CLOSED",
    ]
    assert store.inspect(after=int(str(events[-1]["id"])))["events"] == []


@pytest.mark.parametrize("step", ["backup", "verify", "restore"])
def test_failed_recovery_command_records_an_alert_without_exposing_inputs(tmp_path, step):
    path = tmp_path / "ops.db"
    root = Path(__file__).resolve().parents[3]
    command = [sys.executable, str(root / "scripts" / "accounting_recovery.py"), step]
    missing = str(tmp_path / "missing-private-bundle")
    if step == "backup":
        command += [
            "--container",
            "unused",
            "--database",
            "test",
            "--storage",
            missing,
            "--output",
            str(tmp_path / "output"),
        ]
    else:
        command += ["--bundle", missing, "--manifest-sha256", "0" * 64]
        if step == "restore":
            command += ["--container", "unused", "--output", str(tmp_path / "output")]
    result = subprocess.run(
        command,
        env={**os.environ, "OPERATIONS_DB": str(path), "PYTHONPATH": str(root / "backend")},
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == 1
    assert "missing-private-bundle" not in result.stderr
    store = Operations(path)
    events = store.inspect()["events"]
    assert [e["transition"] for e in events] == ["OPENED", "FAILED"]
    assert events[0]["code"] == f"RECOVERY_{step.upper()}"
    store.recovery(step, True)
    assert [e["transition"] for e in store.inspect()["events"]][-2:] == ["RECOVERED", "SUCCEEDED"]


def test_concurrent_fault_observations_emit_one_alert(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    store = Operations(tmp_path / "ops.db")
    store.probe("READY")
    barrier = Barrier(2)

    def record(_: int) -> None:
        barrier.wait(timeout=3)
        store.probe("DATABASE_UNAVAILABLE")

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(record, range(2)))
    assert [event["transition"] for event in store.inspect()["events"]] == ["OPENED"]
