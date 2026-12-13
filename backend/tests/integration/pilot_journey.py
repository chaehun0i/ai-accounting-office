"""Exercise the Pilot after the existing accounting journey produces a real Export."""

from datetime import UTC, datetime
from unittest.mock import patch
from uuid import UUID, uuid4

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.onboarding.infrastructure.models import OnboardingSessionModel
from tests.integration.closing_steps import request


def exercise_pilot(client, owner, writer, reviewer, period, report, connection):
    path = f"/accounting-pilot/{period}"
    params = {"report_id": report}
    blocked = client.get(path, headers=writer, params=params)
    assert blocked.status_code == 200, blocked.text
    assert "ONBOARDING_INCOMPLETE" in blocked.json()["blockers"]
    payload = {
        "report_id": report,
        "expected_digest": blocked.json()["source_digest"],
        "reason": "합성자료 월마감 검증",
    }
    saved = request(client, writer, path, payload)
    assert saved.status_code == 201 and saved.json()["status"] == "BLOCKED", saved.text

    # This reporting fixture starts at initialized accounting. Mark onboarding as completed
    # to model the already-tested onboarding handoff without changing any ledger entries.
    with Session(connection, join_transaction_mode="create_savepoint") as seed:
        seed.execute(
            update(OnboardingSessionModel)
            .where(OnboardingSessionModel.company_id == UUID(owner["X-Company-ID"]))
            .values(status="COMPLETED", completed_at=datetime.now(UTC))
        )
        seed.commit()
    assert request(client, writer, path, payload).status_code == 409
    source = client.get(path, headers=writer, params=params)
    assert source.status_code == 200, source.text
    assert source.json()["blockers"] == [], source.text
    assert source.json()["customer_validation"] == "NOT_VERIFIED"
    storage = client.app.state.services.report_center.storage
    with patch.object(storage, "read", return_value=b"wrong bytes"):
        broken = client.get(path, headers=writer, params=params)
        assert "EXPORT_ARTIFACT_UNVERIFIED" in broken.json()["blockers"]
    payload["expected_digest"] = source.json()["source_digest"]
    own = request(client, owner, path, payload)
    assert own.status_code == 201, own.text
    self_review = {**payload, "request_id": own.json()["id"], "decision": "PASS"}
    assert request(client, owner, path, self_review).status_code == 409
    key = str(uuid4())
    recorded = request(client, writer, path, payload, key)
    assert recorded.status_code == 201, recorded.text
    assert recorded.json()["status"] == "REVIEW_REQUIRED"
    assert request(client, writer, path, payload, key).json() == recorded.json()
    assert request(client, writer, path, {**payload, "reason": "different"}, key).status_code == 409
    review = {**payload, "request_id": recorded.json()["id"], "decision": "PASS"}
    assert request(client, writer, path, review).status_code == 403
    decision = request(client, reviewer, path, review)
    assert decision.status_code == 201 and decision.json()["status"] == "PASS", decision.text
    assert request(client, owner, path, review).status_code == 409
    other = client.get(path, headers={**owner, "X-Company-ID": str(uuid4())}, params=params)
    assert other.status_code == 404, other.text
    history = client.get(path, headers=owner, params=params).json()["events"]
    assert {event["status"] for event in history} == {"PASS", "BLOCKED", "REVIEW_REQUIRED"}
    assert next(event for event in history if event["status"] == "PASS")["artifact_digest"]
