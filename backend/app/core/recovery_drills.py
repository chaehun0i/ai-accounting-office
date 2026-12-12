"""Monthly recovery drill evidence stored in the operator-only operations database."""

import re
from datetime import UTC, datetime
from time import time
from typing import Any
from uuid import UUID

from app.core.operations import Operations

POLICY_VERSION = "accounting-recovery-monthly-v1"


class RecoveryDrills(Operations):
    def start(self, request: str, receipt: str, retry_of: int | None) -> tuple[int, bool]:
        request = str(UUID(request))
        if not re.fullmatch(r"[0-9a-f]{64}", receipt):
            raise ValueError("invalid trusted receipt")
        with self.transaction() as db:
            previous = db.execute(
                "SELECT * FROM recovery_drills WHERE request_id=?", (request,)
            ).fetchone()
            if previous is not None:
                if (previous["receipt"], previous["retry_of"]) != (receipt, retry_of):
                    raise ValueError("request ID already bound to different evidence")
                return previous["id"], False
            if db.execute("SELECT 1 FROM recovery_drills WHERE status='RUNNING'").fetchone():
                raise ValueError("a recovery drill is already running")
            if (
                retry_of is not None
                and db.execute(
                    "SELECT 1 FROM recovery_drills WHERE id=? AND receipt=? "
                    "AND status IN ('FAILED','INTERRUPTED','INSUFFICIENT')",
                    (retry_of, receipt),
                ).fetchone()
                is None
            ):
                raise ValueError("retry requires a prior unsuccessful drill with the same receipt")
            now = time()
            drill = db.execute(
                "INSERT INTO recovery_drills(request_id,receipt,retry_of,started,status) "
                "VALUES(?,?,?,?,'RUNNING')",
                (request, receipt, retry_of, now),
            ).lastrowid
            assert drill is not None
            self._event(db, None, "RECOVERY_DRILL", "STARTED", now, request)
            return drill, True

    def finish(
        self,
        drill: int,
        *,
        report: dict[str, Any] | None = None,
        failure: str | None = None,
        interrupted: bool = False,
    ) -> dict[str, Any]:
        with self.transaction() as db:
            row = db.execute("SELECT * FROM recovery_drills WHERE id=?", (drill,)).fetchone()
            if row is None or row["status"] != "RUNNING":
                raise ValueError("no active drill for this result")
            now = time()
            snapshot, duration, posted, approvals, artifacts, objects = (None,) * 6
            if report is not None:
                snapshot = datetime.fromisoformat(report["snapshot_at"]).timestamp()
                duration = report["duration_seconds"]
                posted = report["posted_journals"]
                approvals = report["approved_set_events"]
                artifacts = report["report_artifacts"]
                objects = report["storage_objects"]
                if (
                    report["status"] == "VERIFIED"
                    and report["manifest_sha256"] == row["receipt"]
                    and snapshot <= row["started"]
                    and all(count > 0 for count in (posted, approvals, artifacts, objects))
                ):
                    status, reason = "VERIFIED", None
                else:
                    status, reason = "INSUFFICIENT", "REPRESENTATIVE_EVIDENCE_REQUIRED"
            else:
                status = "INTERRUPTED" if interrupted else "FAILED"
                reason = failure
            db.execute(
                "UPDATE recovery_drills SET status=?,reason=?,finished=?,snapshot=?,duration=?,"
                "posted=?,approvals=?,artifacts=?,objects=? WHERE id=?",
                (
                    status,
                    reason,
                    now,
                    snapshot,
                    duration,
                    posted,
                    approvals,
                    artifacts,
                    objects,
                    drill,
                ),
            )
            self._signal(db, "RECOVERY_DRILL", status != "VERIFIED", now, row["request_id"])
            self._event(db, None, "RECOVERY_DRILL", status, now, row["request_id"])
            return dict(db.execute("SELECT * FROM recovery_drills WHERE id=?", (drill,)).fetchone())

    def runs(self, drill: int | None = None) -> list[dict[str, Any]]:
        with self.transaction() as db:
            return [
                dict(row)
                for row in db.execute(
                    "SELECT * FROM recovery_drills WHERE (? IS NULL OR id=?) "
                    "ORDER BY id DESC LIMIT 100",
                    (drill, drill),
                )
            ]

    def readiness(self) -> dict[str, object]:
        with self.transaction() as db:
            now = time()
            latest = db.execute("SELECT * FROM recovery_drills ORDER BY id DESC LIMIT 1").fetchone()
            status = latest["status"] if latest else "NOT_RUN"
            drill = latest["id"] if latest else None
            if status == "VERIFIED":
                month = datetime.fromtimestamp(now, UTC).strftime("%Y-%m")
                age = datetime.fromtimestamp(latest["finished"], UTC).strftime("%Y-%m")
                status = "DRILL_READY" if age == month else "STALE"
            db.execute(
                "INSERT INTO recovery_readiness(drill_id,assessed,policy,status) VALUES(?,?,?,?)",
                (drill, now, POLICY_VERSION, status),
            )
            last_verified = db.execute(
                "SELECT id FROM recovery_drills WHERE status='VERIFIED' ORDER BY id DESC LIMIT 1"
            ).fetchone()
            return {
                "status": status,
                "drill_id": drill,
                "assessed_at": now,
                "policy_version": POLICY_VERSION,
                "production_recovery": "NOT_VERIFIED",
                "unverified": ["PITR_WAL", "OFFSITE_RETENTION", "PRODUCTION_RPO_RTO"],
                "latest_reason": latest["reason"] if latest else None,
                "last_verified_drill_id": last_verified["id"] if last_verified else None,
            }

    def assessments(self) -> list[dict[str, object]]:
        with self.transaction() as db:
            return [
                dict(row)
                for row in db.execute("SELECT * FROM recovery_readiness ORDER BY id DESC LIMIT 100")
            ]

    def handoff(self, incident: int, drill: int) -> None:
        with self.transaction() as db:
            row = db.execute("SELECT * FROM incidents WHERE id=?", (incident,)).fetchone()
            if row is None or not row["code"].startswith("RECOVERY_"):
                raise ValueError("unknown recovery incident")
            if db.execute(
                "SELECT 1 FROM incident_recovery_evidence WHERE incident_id=? AND drill_id=?",
                (incident, drill),
            ).fetchone():
                return
            verified = db.execute(
                "SELECT * FROM recovery_drills WHERE id=? AND status='VERIFIED' AND started>=?",
                (drill, row["last_seen"]),
            ).fetchone()
            if row["closed"] is not None or verified is None:
                raise ValueError(
                    "handoff requires an open incident and a verified drill after the fault"
                )
            db.execute("INSERT INTO incident_recovery_evidence VALUES(?,?)", (incident, drill))
            self._event(db, incident, row["code"], "DRILL_LINKED", time(), verified["request_id"])
