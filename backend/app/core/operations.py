"""Operational state in a local SQLite file, outside the accounting database."""

import json
import logging
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from time import time

WINDOW = 60
READINESS = {
    "DATABASE_UNAVAILABLE": ("critical", "database", "service-readiness.md"),
    "MIGRATION_MISMATCH": ("critical", "schema", "service-readiness.md"),
    "MIGRATION_UNAVAILABLE": ("critical", "schema", "service-readiness.md"),
    "SERVICE_UNREACHABLE": ("critical", "backend", "service-readiness.md"),
}
POLICY = {
    **READINESS,
    "API_FAILURES": ("warning", "application_api", "incident-response.md"),
    "RECOVERY_DRILL": ("critical", "recovery", "accounting-recovery.md"),
    **{
        f"RECOVERY_{step}": ("critical", "recovery", "accounting-recovery.md")
        for step in ("BACKUP", "VERIFY", "RESTORE")
    },
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS http_samples (
    observed REAL NOT NULL, route TEXT NOT NULL, status INTEGER NOT NULL,
    milliseconds INTEGER NOT NULL, request_id TEXT NOT NULL, failed INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS http_sample_time ON http_samples(observed);
CREATE TABLE IF NOT EXISTS incidents (
    id INTEGER PRIMARY KEY, code TEXT NOT NULL, opened REAL NOT NULL,
    last_seen REAL NOT NULL, recovered REAL, acknowledged REAL, closed REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS unclosed_incident ON incidents(code) WHERE closed IS NULL;
CREATE TABLE IF NOT EXISTS latest_probe (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1), observed REAL NOT NULL,
    reason TEXT NOT NULL, request_id TEXT
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY, incident_id INTEGER REFERENCES incidents(id),
    occurred REAL NOT NULL, code TEXT NOT NULL, transition TEXT NOT NULL, request_id TEXT
);
CREATE TABLE IF NOT EXISTS recovery_drills (
    id INTEGER PRIMARY KEY, request_id TEXT NOT NULL UNIQUE,
    receipt TEXT NOT NULL, retry_of INTEGER REFERENCES recovery_drills(id),
    started REAL NOT NULL, finished REAL, snapshot REAL, duration REAL,
    status TEXT NOT NULL
        CHECK(status IN ('RUNNING','VERIFIED','FAILED','INTERRUPTED','INSUFFICIENT')),
    reason TEXT, posted INTEGER, approvals INTEGER, artifacts INTEGER, objects INTEGER
);
CREATE UNIQUE INDEX IF NOT EXISTS active_recovery_drill
ON recovery_drills(status) WHERE status='RUNNING';
CREATE TABLE IF NOT EXISTS recovery_readiness (
    id INTEGER PRIMARY KEY, drill_id INTEGER REFERENCES recovery_drills(id),
    assessed REAL NOT NULL, policy TEXT NOT NULL, status TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS incident_recovery_evidence (
    incident_id INTEGER NOT NULL REFERENCES incidents(id),
    drill_id INTEGER NOT NULL REFERENCES recovery_drills(id),
    PRIMARY KEY (incident_id, drill_id)
);
"""
logger = logging.getLogger("accounting_office")


class Operations:
    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, timeout=0.2)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.executescript(SCHEMA)
            with db:
                db.execute("BEGIN IMMEDIATE")
                yield db

    @staticmethod
    def _event(
        db: sqlite3.Connection,
        incident: int | None,
        code: str,
        transition: str,
        now: float,
        request_id: str | None = None,
    ) -> None:
        db.execute(
            "INSERT INTO events(incident_id,occurred,code,transition,request_id) VALUES(?,?,?,?,?)",
            (incident, now, code, transition, request_id),
        )

    def _signal(
        self,
        db: sqlite3.Connection,
        code: str,
        active: bool,
        now: float,
        request_id: str | None = None,
    ) -> None:
        row = db.execute(
            "SELECT * FROM incidents WHERE code = ? AND closed IS NULL", (code,)
        ).fetchone()
        if row is None:
            if active:
                result = db.execute(
                    "INSERT INTO incidents(code,opened,last_seen) VALUES(?,?,?)", (code, now, now)
                )
                self._event(db, result.lastrowid, code, "OPENED", now, request_id)
        elif active:
            db.execute(
                "UPDATE incidents SET last_seen=?, recovered=NULL, "
                "acknowledged=CASE WHEN recovered IS NULL THEN acknowledged END WHERE id=?",
                (now, row["id"]),
            )
            if row["recovered"] is not None:
                self._event(db, row["id"], code, "REOPENED", now, request_id)
        elif row["recovered"] is None:
            db.execute("UPDATE incidents SET recovered=? WHERE id=?", (now, row["id"]))
            self._event(db, row["id"], code, "RECOVERED", now, request_id)

    def request(
        self, route: str, status: int, milliseconds: int, request_id: str, *, failed: bool
    ) -> None:
        with self.transaction() as db:
            now = time()
            db.execute(
                "INSERT INTO http_samples VALUES(?,?,?,?,?,?)",
                (now, route, status, milliseconds, request_id, failed),
            )
            if failed:
                failures = db.execute(
                    "SELECT count(*) FROM http_samples WHERE observed>=? AND failed=1",
                    (now - WINDOW,),
                ).fetchone()[0]
                if failures >= 3:
                    self._signal(db, "API_FAILURES", True, now, request_id)

    def probe(
        self, reason: str, request_id: str | None = None, *, started: float | None = None
    ) -> None:
        with self.transaction() as db:
            now = time()
            result = db.execute(
                "INSERT INTO latest_probe VALUES(1,?,?,?) ON CONFLICT(singleton) DO UPDATE "
                "SET observed=excluded.observed, reason=excluded.reason, "
                "request_id=excluded.request_id WHERE latest_probe.observed <= excluded.observed",
                (started if started is not None else now, reason, request_id),
            )
            if result.rowcount == 0:
                return
            for code in READINESS:
                # A failed probe can establish a fault, only READY establishes recovery.
                if code == reason or reason == "READY":
                    self._signal(db, code, code == reason, now, request_id)
            if reason == "READY":
                incident = db.execute(
                    "SELECT last_seen FROM incidents WHERE code='API_FAILURES' AND closed IS NULL"
                ).fetchone()
                if incident is not None:
                    recent = db.execute(
                        "SELECT count(*) FROM http_samples WHERE observed>=? AND failed=1",
                        (now - WINDOW,),
                    ).fetchone()[0]
                    success = db.execute(
                        "SELECT 1 FROM http_samples WHERE observed>? "
                        "AND status<400 AND failed=0 LIMIT 1",
                        (incident["last_seen"],),
                    ).fetchone()
                    if not recent and success is not None:
                        self._signal(db, "API_FAILURES", False, now, request_id)
            db.execute("DELETE FROM http_samples WHERE observed < ?", (now - 3600,))

    def recovery(self, step: str, ok: bool) -> None:
        code = f"RECOVERY_{step.upper()}"
        if code not in POLICY or step not in {"backup", "verify", "restore"}:
            raise ValueError("unknown recovery operation")
        with self.transaction() as db:
            now = time()
            self._signal(db, code, not ok, now)
            self._event(db, None, code, "SUCCEEDED" if ok else "FAILED", now)

    def respond(self, identity: int, action: str) -> None:
        with self.transaction() as db:
            now = time()
            incident = db.execute("SELECT * FROM incidents WHERE id=?", (identity,)).fetchone()
            if incident is None or action not in {"acknowledged", "closed"}:
                raise ValueError("unknown incident or action")
            if incident[action] is not None:
                return
            trace = None
            if action == "closed":
                latest = db.execute(
                    "SELECT reason, observed, request_id FROM latest_probe"
                ).fetchone()
                if (
                    incident["recovered"] is None
                    or incident["acknowledged"] is None
                    or latest is None
                    or latest["reason"] != "READY"
                    or now - latest["observed"] > WINDOW
                ):
                    raise ValueError("acknowledgement and fresh verified recovery required")
                trace = latest["request_id"]
                if (
                    incident["code"].startswith("RECOVERY_")
                    and db.execute(
                        "SELECT 1 FROM incident_recovery_evidence e "
                        "JOIN recovery_drills d ON d.id=e.drill_id "
                        "WHERE e.incident_id=? AND d.started>=? AND d.status='VERIFIED'",
                        (identity, incident["last_seen"]),
                    ).fetchone()
                    is None
                ):
                    raise ValueError("verified recovery drill evidence required")
            if incident["closed"] is not None:
                raise ValueError("incident is closed")
            # The column is selected from the fixed allowlist above.
            db.execute(f"UPDATE incidents SET {action}=? WHERE id=?", (now, identity))
            self._event(db, identity, incident["code"], action.upper(), now, trace)

    @staticmethod
    def _with_policy(row: sqlite3.Row) -> dict[str, object]:
        severity, impact, runbook = POLICY[row["code"]]
        return dict(row) | {"severity": severity, "impact": impact, "runbook": runbook}

    def inspect(self, after: int = 0) -> dict[str, list[dict[str, object]]]:
        with self.transaction() as db:
            incidents = [
                self._with_policy(row)
                for row in db.execute("SELECT * FROM incidents ORDER BY id DESC LIMIT 100")
            ]
            for incident in incidents:
                incident["recovery_drill_ids"] = [
                    row[0]
                    for row in db.execute(
                        "SELECT drill_id FROM incident_recovery_evidence "
                        "WHERE incident_id=? ORDER BY drill_id",
                        (incident["id"],),
                    )
                ]
            events = [
                self._with_policy(row)
                for row in db.execute(
                    "SELECT * FROM events WHERE id>? ORDER BY id LIMIT 100", (after,)
                )
            ]
            metrics = [
                dict(row)
                for row in db.execute(
                    "SELECT route, count(*) AS requests, sum(failed) AS failures, "
                    "sum(status BETWEEN 400 AND 499 AND failed=0) AS blocked, "
                    "avg(milliseconds) AS avg_ms, max(milliseconds) AS max_ms "
                    "FROM http_samples WHERE observed>=? GROUP BY route ORDER BY route",
                    (time() - WINDOW,),
                )
            ]
            readiness = [
                dict(row)
                for row in db.execute("SELECT observed, reason, request_id FROM latest_probe")
            ]
        return {
            "incidents": incidents,
            "events": events,
            "last_60s": metrics,
            "readiness": readiness,
        }


def observe_request(
    store: Operations | None,
    route: str,
    status: int,
    milliseconds: int,
    request_id: str,
    correlation_id: str,
    command_failed: bool = False,
) -> None:
    if store is None:
        return
    failed = status >= 500 or command_failed
    try:
        logger.info(
            json.dumps(
                {
                    "event": "http_request",
                    "route": route,
                    "status": status,
                    "outcome": "failed" if failed else "blocked" if status >= 400 else "succeeded",
                    "elapsed_ms": milliseconds,
                    "request_id": request_id,
                    "correlation_id": correlation_id,
                }
            )
        )
        if route not in {"/health", "/ready"}:
            store.request(route, status, milliseconds, request_id, failed=failed)
    except (OSError, sqlite3.Error):
        logger.warning('{"event":"operations_store_unavailable"}')


def observe_recovery(path: str | None, step: str, ok: bool) -> None:
    if path:
        try:
            Operations(Path(path)).recovery(step, ok)
        except (OSError, sqlite3.Error):
            logger.warning('{"event":"operations_store_unavailable"}')
