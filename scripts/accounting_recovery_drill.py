"""Run, inspect and hand off isolated recovery drills as an OS-authorized operator."""

import argparse
import json
import os
import sqlite3
import subprocess
from collections.abc import Callable
from pathlib import Path
from uuid import UUID

from accounting_recovery import RecoveryError, restore
from app.core.recovery_drills import RecoveryDrills
from sqlalchemy.exc import SQLAlchemyError


def execute(
    store: RecoveryDrills,
    request: str,
    receipt: str,
    retry_of: int | None,
    operation: Callable[[], dict],
) -> dict:
    drill, created = store.start(request, receipt, retry_of)
    if not created:
        return store.runs(drill)[0]
    try:
        report = operation()
    except KeyboardInterrupt:
        return store.finish(drill, failure="OPERATOR_INTERRUPTED", interrupted=True)
    except RecoveryError as exc:
        return store.finish(drill, failure=exc.code)
    except (
        OSError,
        ValueError,
        KeyError,
        RuntimeError,
        SQLAlchemyError,
        subprocess.SubprocessError,
    ):
        return store.finish(drill, failure="RECOVERY_TOOL_FAILED")
    return store.finish(drill, report=report)


def drill_operation(args: argparse.Namespace, store: RecoveryDrills) -> dict:
    bundle = args.bundle.resolve(strict=True)
    source = args.source_storage.resolve(strict=True)
    root = args.isolated_root.resolve(strict=True)
    if not all(path.is_dir() for path in (bundle, source, root)):
        raise ValueError("bundle and storage roots must be directories")
    for protected in (bundle, source):
        if root.is_relative_to(protected) or protected.is_relative_to(root):
            raise ValueError("isolated root overlaps protected storage")
        if store.path.resolve().is_relative_to(protected):
            raise ValueError("operations database overlaps protected storage")
    output = root / f"drill-{UUID(args.request_id)}"
    if output.exists() or output.is_symlink():
        raise RecoveryError("drill output already exists")
    return restore(args.container, bundle, args.manifest_sha256, output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=os.getenv("OPERATIONS_DB") or None)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run")
    run.add_argument("--request-id", required=True)
    run.add_argument("--retry-of", type=int)
    run.add_argument("--manifest-sha256", required=True)
    run.add_argument("--container", required=True)
    for name in ("bundle", "source-storage", "isolated-root"):
        run.add_argument(f"--{name}", type=Path, required=True)
    history = commands.add_parser("history")
    history.add_argument("--id", type=int)
    interrupted = commands.add_parser("record-interruption")
    interrupted.add_argument("--id", type=int, required=True)
    interrupted.add_argument("--process-stopped", required=True, action="store_true")
    commands.add_parser("readiness")
    commands.add_parser("assessments")
    handoff = commands.add_parser("handoff")
    handoff.add_argument("--incident", type=int, required=True)
    handoff.add_argument("--drill", type=int, required=True)
    args = parser.parse_args()
    if args.db is None:
        parser.error("Configure OPERATIONS_DB or --db")
    store = RecoveryDrills(args.db)
    try:
        if args.command == "run":
            # Reject a history-store path in the inputs before opening SQLite.
            if any(
                store.path.resolve().is_relative_to(path.resolve())
                for path in (args.bundle, args.source_storage)
            ):
                parser.error("operations database overlaps protected storage")
            result = execute(
                store,
                args.request_id,
                args.manifest_sha256,
                args.retry_of,
                lambda: drill_operation(args, store),
            )
        elif args.command == "history":
            result = store.runs(args.id)
        elif args.command == "readiness":
            result = store.readiness()
        elif args.command == "assessments":
            result = store.assessments()
        elif args.command == "record-interruption":
            result = store.finish(
                args.id, failure="PROCESS_STOP_CONFIRMED", interrupted=True
            )
        else:
            store.handoff(args.incident, args.drill)
            result = {
                "incident_id": args.incident,
                "drill_id": args.drill,
                "status": "LINKED",
            }
    except ValueError as exc:
        parser.exit(1, f"FAILED: {exc}\n")
    except (sqlite3.Error, OSError):
        parser.exit(1, "FAILED: operations store unavailable\n")
    print(json.dumps(result, indent=2))
    if args.command == "run" and result["status"] != "VERIFIED":
        parser.exit(1)


if __name__ == "__main__":
    main()
