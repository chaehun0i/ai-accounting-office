"""Run explicitly against a fresh recovery drill DB and an isolated Docker cluster."""

import json
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

from sqlalchemy import text

from app.core.recovery_drills import RecoveryDrills
from tests.integration import test_equity_statement
from tests.integration.test_intake_api import setup, upload

ROOT = Path(__file__).resolve().parents[3]


def test_recovery_drill(api_client, auth_service, tmp_path, db_engine):
    source = os.environ["ACCOUNTING_RECOVERY_SOURCE_CONTAINER"]
    target = os.environ["ACCOUNTING_RECOVERY_TARGET_CONTAINER"]
    assert source != target
    assert db_engine.url.database.startswith("accounting_recovery_drill")
    assert db_engine.url.database.endswith("_test")
    _, connection = auth_service
    assert connection.scalar(text("SELECT count(*) FROM companies")) == 0
    test_equity_statement.test_equity_rollforward_uses_prior_bs_and_current_is(
        api_client, auth_service, False
    )
    # A separate company's original intake file also has to survive.
    headers, _ = setup(api_client, auth_service)
    upload(api_client, headers)
    connection.commit()
    folder = ROOT / ".local" / "release-gate" / f"drill_{uuid4().hex}"
    folder.mkdir(parents=True)
    bundle = folder / "backup"
    restored = folder / "restored"

    def run(*args, ok=True, script="accounting_recovery.py"):
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / script), *map(str, args)],
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        assert (result.returncode == 0) == ok, result.stderr
        return json.loads(result.stdout) if ok else result.stderr

    def take_backup(output, ok=True):
        return run(
            "backup",
            "--container",
            source,
            "--database",
            db_engine.url.database,
            "--storage",
            tmp_path,
            "--output",
            output,
            ok=ok,
        )

    def recover(container, output, ok=True):
        return run(
            "restore",
            "--container",
            container,
            "--bundle",
            bundle,
            "--manifest-sha256",
            receipt["manifest_sha256"],
            "--output",
            output,
            ok=ok,
        )

    orphan = tmp_path / ("a" * 32) / ("b" * 32)
    orphan.parent.mkdir()
    orphan.write_bytes(b"unreferenced")
    receipt = take_backup(bundle)
    assert receipt["source_unreferenced_observed"] >= 1
    assert not (bundle / "objects" / orphan.relative_to(tmp_path)).exists()
    assert (
        run("verify", "--bundle", bundle, "--manifest-sha256", receipt["manifest_sha256"])["status"]
        == "VERIFIED"
    )
    assert "trusted receipt" in run(
        "verify", "--bundle", bundle, "--manifest-sha256", "0" * 64, ok=False
    )
    assert receipt["files"] >= 5
    assert "separate PostgreSQL cluster" in recover(source, restored, ok=False)
    assert not restored.exists()
    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    key = next(iter(manifest["files"]))
    object_file = bundle / "objects" / key
    contents = object_file.read_bytes()
    object_file.unlink()
    assert "missing" in recover(target, restored, ok=False)
    object_file.write_bytes(b"corrupted")
    assert "changed" in recover(target, restored, ok=False)
    object_file.write_bytes(contents)
    local_object = tmp_path / key
    local_object.unlink()
    failed_bundle = folder / "failed-backup"
    assert "missing" in take_backup(failed_bundle, ok=False)
    assert not failed_bundle.exists()
    local_object.write_bytes(contents)

    report = recover(target, restored)
    assert report["status"] == "VERIFIED"
    assert report["companies"] >= 2 and report["posted_journals"] > 0
    assert report["approved_set_events"] >= 1 and report["evidence_records"] >= 1
    assert report["report_artifacts"] >= 4 and report["storage_objects"] == receipt["files"]
    assert json.loads((restored / "recovery-report.json").read_text()) == report
    original_report = (restored / "recovery-report.json").read_bytes()
    recover(target, restored, ok=False)
    take_backup(bundle, ok=False)
    assert (restored / "recovery-report.json").read_bytes() == original_report
    assert connection.scalar(text("SELECT count(*) FROM companies")) == report["companies"]
    print(json.dumps(report))

    ops = folder / "operations.sqlite3"
    isolated_root = folder / "managed"
    isolated_root.mkdir()
    store = RecoveryDrills(ops)

    def managed(container, request, *extra, ok=True):
        return run(
            "--db",
            ops,
            "run",
            "--request-id",
            request,
            "--container",
            container,
            "--bundle",
            bundle,
            "--manifest-sha256",
            receipt["manifest_sha256"],
            "--source-storage",
            tmp_path,
            "--isolated-root",
            isolated_root,
            *extra,
            ok=ok,
            script="accounting_recovery_drill.py",
        )

    before = (bundle / "manifest.json").read_bytes()
    managed(source, uuid4(), ok=False)
    failed = store.runs()[0]
    assert failed["status"] == "FAILED"
    assert failed["reason"] == "SOURCE_CLUSTER_REJECTED"
    assert not list(isolated_root.iterdir())
    incident = store.inspect()["incidents"][0]["id"]
    key = uuid4()
    verified = managed(target, key, "--retry-of", failed["id"])
    assert verified["status"] == "VERIFIED"
    assert verified["posted"] == report["posted_journals"]
    assert verified["approvals"] == report["approved_set_events"]
    assert verified["artifacts"] == report["report_artifacts"]
    assert managed(target, key, "--retry-of", failed["id"]) == verified
    store.handoff(incident, verified["id"])
    store.respond(incident, "acknowledged")
    store.probe("READY")
    store.respond(incident, "closed")
    assert store.readiness()["status"] == "DRILL_READY"
    assert (bundle / "manifest.json").read_bytes() == before
    assert local_object.read_bytes() == contents
    assert connection.scalar(text("SELECT count(*) FROM companies")) == report["companies"]
    print(json.dumps({"managed_duration_seconds": verified["duration"]}))


def test_snapshot_excludes_later_storage_registration(
    api_client, auth_service, tmp_path, db_engine, monkeypatch
):
    source = os.environ["ACCOUNTING_RECOVERY_SOURCE_CONTAINER"]
    assert db_engine.url.database.startswith("accounting_recovery_drill")
    assert db_engine.url.database.endswith("_test")
    _, connection = auth_service
    assert connection.scalar(text("SELECT count(*) FROM companies")) == 0
    headers, _ = setup(api_client, auth_service)
    upload(api_client, headers)
    connection.commit()
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import accounting_recovery

    original_dump = accounting_recovery.docker_stream
    later_id = uuid4()
    with db_engine.connect() as read:
        original_key = read.scalar(text("SELECT storage_key FROM storage_objects"))
    later_key = f"{original_key.split('/')[0]}/{later_id.hex}"

    def write_after_snapshot(*args, **kwargs):
        (tmp_path / later_key).write_bytes((tmp_path / original_key).read_bytes())
        with db_engine.begin() as write:
            write.execute(
                text("""
                    INSERT INTO storage_objects (
                        id, company_id, storage_provider, storage_key, original_filename,
                        content_type, size_bytes, sha256, status, created_by, created_at
                    )
                    SELECT :identifier, company_id, storage_provider, :key, original_filename,
                           content_type, size_bytes, sha256, status, created_by, created_at
                    FROM storage_objects WHERE storage_key = :original
                """),
                {"identifier": later_id, "key": later_key, "original": original_key},
            )
        original_dump(*args, **kwargs)

    folder = ROOT / ".local" / "release-gate" / f"drill_race_{uuid4().hex}"
    folder.mkdir(parents=True)
    with monkeypatch.context() as patch:
        patch.setattr(accounting_recovery, "docker_stream", write_after_snapshot)
        receipt = accounting_recovery.backup(
            source, db_engine.url.database, tmp_path, folder / "backup"
        )
    assert receipt["files"] == 1 and receipt["source_unreferenced_observed"] == 1
    with db_engine.connect() as read:
        assert read.scalar(text("SELECT count(*) FROM storage_objects")) == 2
    report = accounting_recovery.restore(
        os.environ["ACCOUNTING_RECOVERY_TARGET_CONTAINER"],
        folder / "backup",
        receipt["manifest_sha256"],
        folder / "restored",
    )
    assert report["storage_objects"] == 1 and report["evidence_records"] == 1
    assert not (folder / "restored" / "objects" / later_key).exists()
