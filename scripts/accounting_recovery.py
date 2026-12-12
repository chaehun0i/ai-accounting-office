"""Back up or restore one accounting database and its referenced local objects."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from sqlalchemy import Connection, create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError
from verify_postgres_recovery import docker, fingerprint_connection
from verify_storage_recovery import manifest as storage_inventory

KEY = re.compile(r"[0-9a-f]{32}/[0-9a-f]{32}")
SHA = re.compile(r"[0-9a-f]{64}")
DUMP = "database.dump"
MANIFEST = "manifest.json"


class RecoveryError(RuntimeError):
    """An operator-safe recovery failure."""

    def __init__(
        self, message: str, code: str = "RECOVERY_VALIDATION_REJECTED"
    ) -> None:
        super().__init__(message)
        self.code = code


def database_url(container: str, database: str) -> URL:
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,62}", database):
        raise RecoveryError("Invalid database name")
    info = json.loads(docker("inspect", "--", container))[0]
    values = dict(item.split("=", 1) for item in info["Config"]["Env"] if "=" in item)
    port = next(
        item["HostPort"]
        for item in info["NetworkSettings"]["Ports"]["5432/tcp"]
        if item["HostIp"] in ("127.0.0.1", "0.0.0.0")
    )
    return URL.create(
        "postgresql+psycopg",
        username=values.get("POSTGRES_USER", "postgres"),
        password=values["POSTGRES_PASSWORD"],
        host="127.0.0.1",
        port=int(port),
        database=database,
        query={"connect_timeout": "5"},
    )


def docker_stream(
    container: str, command: list[str], archive: Path, *, restore: bool
) -> None:
    with archive.open("rb" if restore else "xb") as stream:
        result = subprocess.run(
            ["docker", "exec", "-i", "--", container, *command],
            stdin=stream if restore else subprocess.DEVNULL,
            stdout=subprocess.DEVNULL if restore else stream,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=14400,
        )
        if result.returncode:
            raise RecoveryError(f"{command[0]} failed")
        if not restore:
            stream.flush()
            os.fsync(stream.fileno())


def file_record(path: Path) -> dict:
    if path.resolve(strict=True) != path or not path.is_file():
        raise RecoveryError("Unexpected file type or link")
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
        return {"size": stream.tell(), "sha256": digest}


def object_path(root: Path, key: str) -> Path:
    if not KEY.fullmatch(key):
        raise RecoveryError("Invalid company storage key")
    path = root / key
    if path.resolve() != path:
        raise RecoveryError("Storage links are forbidden")
    return path


def copy_objects(source: Path, destination: Path, files: dict) -> None:
    destination.mkdir(mode=0o700)
    for key, expected in files.items():
        path = object_path(source, key)
        if not path.is_file():
            raise RecoveryError("Referenced storage object is missing")
        with path.open("rb") as stream:
            content = stream.read(expected["size"] + 1)
        if (
            len(content) != expected["size"]
            or hashlib.sha256(content).hexdigest() != expected["sha256"]
        ):
            raise RecoveryError("Referenced storage object differs from its DB record")
        target = object_path(destination, key)
        target.parent.mkdir(mode=0o700, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())


def read_references(connection: Connection) -> dict:
    rows = connection.execute(
        text("""
        SELECT company_id, storage_key, sha256, size_bytes, storage_provider
        FROM storage_objects WHERE status <> 'DELETED' ORDER BY storage_key
    """)
    )
    files = {}
    for company, key, sha, size, provider in rows:
        if (
            provider != "LOCAL"
            or not KEY.fullmatch(key)
            or key.split("/")[0] != company.hex
            or not SHA.fullmatch(sha)
            or not 0 < size <= 2_000_000
            or key in files
        ):
            raise RecoveryError("Invalid or unsupported storage reference")
        files[key] = {"size": size, "sha256": sha}
    return files


def validate_bundle(bundle: Path, manifest_sha: str) -> dict:
    if (
        not SHA.fullmatch(manifest_sha)
        or file_record(bundle / MANIFEST)["sha256"] != manifest_sha
    ):
        raise RecoveryError(
            "Manifest digest does not match the trusted receipt", "RECEIPT_MISMATCH"
        )
    data = json.loads((bundle / MANIFEST).read_text(encoding="utf-8"))
    if data["version"] != 1 or file_record(bundle / DUMP) != data["archive"]:
        raise RecoveryError(
            "Unsupported manifest or corrupted database archive", "INVALID_ARCHIVE"
        )
    if {entry.name for entry in bundle.iterdir()} != {DUMP, MANIFEST, "objects"}:
        raise RecoveryError("Unexpected bundle entries")
    if (bundle / "objects").resolve(strict=True) != bundle / "objects":
        raise RecoveryError("Unexpected object directory link")
    actual = storage_inventory(bundle / "objects")
    if actual != {key: value["sha256"] for key, value in data["files"].items()}:
        raise RecoveryError(
            "Bundle files are missing, changed or unreferenced",
            "BUNDLE_OBJECT_MISMATCH",
        )
    for key, expected in data["files"].items():
        if file_record(object_path(bundle / "objects", key)) != expected:
            raise RecoveryError("Bundle file metadata mismatch")
    return data


def cluster_id(connection: Connection) -> str:
    return connection.scalar(
        text("SELECT system_identifier::text FROM pg_control_system()")
    )


def backup(container: str, database: str, storage: Path, output: Path) -> dict:
    started = time.monotonic()
    storage = storage.resolve(strict=True)
    output = output.resolve()
    if not storage.is_dir() or output.is_relative_to(storage) or output.exists():
        raise RecoveryError("Use existing storage and a separate, new backup path")
    staging = output.with_name(f"{output.name}.{uuid4().hex}.partial")
    staging.mkdir(mode=0o700)
    engine = create_engine(
        database_url(container, database), isolation_level="REPEATABLE READ"
    )
    try:
        with engine.begin() as connection:
            connection.execute(text("SET TRANSACTION READ ONLY"))
            snapshot, at = connection.execute(
                text("SELECT pg_export_snapshot(), statement_timestamp()")
            ).one()
            files = read_references(connection)
            source_cluster = cluster_id(connection)
            verify_database(connection)
            tables = fingerprint_connection(connection)
            docker_stream(
                container,
                [
                    "pg_dump",
                    "-w",
                    "-U",
                    engine.url.username,
                    "-d",
                    database,
                    "-Fc",
                    "--lock-wait-timeout=5s",
                    f"--snapshot={snapshot}",
                ],
                staging / DUMP,
                restore=False,
            )
            copy_objects(storage, staging / "objects", files)
    finally:
        engine.dispose()
    # Source inventory is observational: writers may have produced new files since the snapshot.
    unreferenced = len(storage_inventory(storage).keys() - files.keys())
    data = {
        "version": 1,
        "source_cluster": source_cluster,
        "snapshot_at": at.isoformat(),
        "tables": tables,
        "files": files,
        "archive": file_record(staging / DUMP),
        "source_unreferenced_observed": unreferenced,
    }
    with (staging / MANIFEST).open("x", encoding="utf-8") as stream:
        json.dump(data, stream, sort_keys=True)
        stream.flush()
        os.fsync(stream.fileno())
    receipt = file_record(staging / MANIFEST)["sha256"]
    validate_bundle(staging, receipt)
    # Reserve the final name atomically. A failed or interrupted publication has no manifest.
    output.mkdir(mode=0o700)
    for name in (DUMP, "objects", MANIFEST):
        (staging / name).rename(output / name)
    staging.rmdir()
    return {
        "manifest_sha256": receipt,
        "snapshot_at": data["snapshot_at"],
        "files": len(files),
        "source_unreferenced_observed": unreferenced,
        "duration_seconds": round(time.monotonic() - started, 2),
    }


def restore(container: str, bundle: Path, receipt: str, output: Path) -> dict:
    started = time.monotonic()
    requested_at = datetime.now(UTC)
    data = validate_bundle(bundle.resolve(strict=True), receipt)
    output = output.resolve()
    if output.is_relative_to(bundle.resolve()):
        raise RecoveryError("Restore destination cannot be inside the backup")
    admin = create_engine(database_url(container, "postgres"))
    try:
        with admin.connect() as connection:
            if cluster_id(connection) == data["source_cluster"]:
                raise RecoveryError(
                    "Restore requires a separate PostgreSQL cluster",
                    "SOURCE_CLUSTER_REJECTED",
                )
        database = f"recovery_{uuid4().hex}"
        output.mkdir(mode=0o700)
        copy_objects(bundle.resolve() / "objects", output / "objects", data["files"])
        docker(
            "exec",
            "--",
            container,
            "createdb",
            "-w",
            "-U",
            admin.url.username,
            "-T",
            "template0",
            database,
        )
        docker_stream(
            container,
            [
                "pg_restore",
                "-w",
                "-U",
                admin.url.username,
                "-d",
                database,
                "--single-transaction",
                "--exit-on-error",
                "--no-owner",
                "--no-privileges",
            ],
            bundle.resolve() / DUMP,
            restore=True,
        )
        restored = create_engine(
            admin.url.set(database=database), isolation_level="REPEATABLE READ"
        )
        try:
            with restored.begin() as connection:
                connection.execute(text("SET TRANSACTION READ ONLY"))
                if (
                    read_references(connection) != data["files"]
                    or fingerprint_connection(connection) != data["tables"]
                ):
                    raise RecoveryError(
                        "Restored database differs from its source snapshot"
                    )
                result = verify_restored(connection, output / "objects")
        finally:
            restored.dispose()
    finally:
        admin.dispose()
    report = {
        "status": "VERIFIED",
        "database": database,
        "manifest_sha256": receipt,
        "snapshot_at": data["snapshot_at"],
        "snapshot_age_seconds_at_restore": round(
            (
                requested_at - datetime.fromisoformat(data["snapshot_at"])
            ).total_seconds(),
            2,
        ),
        "duration_seconds": round(time.monotonic() - started, 2),
        **result,
    }
    temp_report = output / "recovery-report.partial"
    temp_report.write_text(json.dumps(report, indent=2), encoding="utf-8")
    temp_report.rename(output / "recovery-report.json")
    return report


def verify_restored(connection: Connection, storage: Path) -> dict:
    files = read_references(connection)
    if storage_inventory(storage) != {
        key: record["sha256"] for key, record in files.items()
    }:
        raise RecoveryError("Restored store does not match the restored DB inventory")
    return {"storage_objects": len(files), **verify_database(connection)}


def verify_database(connection: Connection) -> dict:
    invalid_journal = connection.scalar(
        text("""
        SELECT EXISTS (
            SELECT j.id FROM journal_entries j
            LEFT JOIN journal_lines l
              ON l.company_id = j.company_id AND l.journal_entry_id = j.id
            WHERE j.status = 'POSTED'
            GROUP BY j.company_id, j.id
            HAVING count(l.id) < 2 OR sum(l.debit_amount) <> sum(l.credit_amount)
        )
    """)
    )
    if invalid_journal:
        raise RecoveryError("Posted journal lines are incomplete or unbalanced")
    missing_evidence = connection.scalar(
        text("""
        SELECT EXISTS (
            SELECT 1 FROM evidences e
            LEFT JOIN storage_objects s
              ON s.company_id = e.company_id AND s.id = e.storage_object_id
                 AND s.sha256 = e.sha256 AND s.status <> 'DELETED'
            WHERE s.id IS NULL
        )
    """)
    )
    if missing_evidence:
        raise RecoveryError("Evidence has no matching retained storage reference")

    invalid = connection.scalar(
        text("""
        SELECT count(*) FROM report_generation_runs r
        FULL JOIN report_generation_artifacts a
          ON a.company_id = r.company_id AND a.run_id = r.id
        LEFT JOIN storage_objects s ON s.company_id = a.company_id AND s.id = a.storage_object_id
        WHERE (r.status = 'COMPLETED') IS DISTINCT FROM (a.id IS NOT NULL)
           OR (a.id IS NOT NULL AND (
               s.id IS NULL OR s.status = 'DELETED'
               OR s.size_bytes <> a.size_bytes OR s.sha256 <> a.file_sha256))
    """)
    )
    if invalid:
        raise RecoveryError(
            "Restored report run, artifact or storage reference mismatch"
        )
    invalid_approvals = connection.scalar(
        text("""
        SELECT count(*)
        FROM report_generation_runs r
        WHERE r.report_code = 'FINANCIAL_STATEMENT_SET' AND r.status = 'COMPLETED'
          AND NOT EXISTS (
              SELECT 1
              FROM statement_set_revisions v
              JOIN statement_set_review_events e
                ON e.company_id = v.company_id AND e.statement_id = v.id
              WHERE v.company_id = r.company_id AND v.period_id = r.period_id
                AND v.statement_set_id = r.statement_set_id
                AND v.snapshot_digest = r.source_digest
                AND e.source_digest = v.snapshot_digest AND e.status = 'APPROVED'
                AND e.actor_id <> e.requested_by AND e.created_at <= r.completed_at
          )
    """)
    )
    if invalid_approvals:
        raise RecoveryError(
            "Completed statement-set export lacks a matching historical approval"
        )
    facts = (
        connection.execute(
            text("""
        SELECT
            (SELECT count(*) FROM companies) AS companies,
            (SELECT count(*) FROM accounting_periods WHERE status = 'CLOSED') AS closed_periods,
            (SELECT count(*) FROM journal_entries WHERE status = 'POSTED') AS posted_journals,
            (SELECT count(*) FROM statement_set_review_events WHERE status = 'APPROVED')
                AS approved_set_events,
            (SELECT count(*) FROM evidences) AS evidence_records
    """)
        )
        .mappings()
        .one()
    )
    return {
        **facts,
        "report_artifacts": connection.scalar(
            text("SELECT count(*) FROM report_generation_artifacts")
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("backup", "verify", "restore"):
        command = commands.add_parser(name)
        if name != "verify":
            command.add_argument("--container", required=True)
            command.add_argument("--output", type=Path, required=True)
        if name == "backup":
            command.add_argument("--database", required=True)
            command.add_argument("--storage", type=Path, required=True)
        else:
            command.add_argument("--bundle", type=Path, required=True)
            command.add_argument("--manifest-sha256", required=True)
    args = parser.parse_args()
    ok = False
    try:
        if args.command == "backup":
            result = backup(args.container, args.database, args.storage, args.output)
        elif args.command == "verify":
            data = validate_bundle(
                args.bundle.resolve(strict=True), args.manifest_sha256
            )
            result = {
                "status": "VERIFIED",
                "snapshot_at": data["snapshot_at"],
                "files": len(data["files"]),
            }
        else:
            result = restore(
                args.container, args.bundle, args.manifest_sha256, args.output
            )
        ok = True
    except RecoveryError as exc:
        parser.exit(1, f"FAILED: {exc}\n")
    except (
        OSError,
        ValueError,
        KeyError,
        RuntimeError,
        StopIteration,
        SQLAlchemyError,
        subprocess.SubprocessError,
        KeyboardInterrupt,
    ):
        parser.exit(
            1,
            "FAILED: recovery interrupted or an I/O, database or tool operation failed\n",
        )
    finally:
        if operations_db := os.environ.get("OPERATIONS_DB"):
            try:
                from app.core.operations import observe_recovery
            except ImportError:
                print(
                    "Operations adapter unavailable; install the backend package",
                    file=sys.stderr,
                )
            else:
                observe_recovery(operations_db, args.command, ok)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
