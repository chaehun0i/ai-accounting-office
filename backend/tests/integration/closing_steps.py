"""Shared API steps for the supported monthly-close path."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from app.companies.infrastructure.models import MembershipModel


def request(client, headers, path, payload=None, key=None):
    return client.post(
        path,
        headers={**headers, "Idempotency-Key": key or str(uuid4())},
        json=payload or {},
    )


def reviewer(client, owner, connection):
    response = client.post(
        "/auth/register",
        json={"email": "reviewer-closing@example.com", "password": "StrongPassword!2026"},
    )
    assert response.status_code == 201, response.text
    token = response.json()["access_token"]
    user = client.get("/auth/me", headers={"Authorization": "Bearer " + token}).json()
    with Session(connection, join_transaction_mode="create_savepoint") as session:
        session.add(
            MembershipModel(
                id=uuid4(),
                company_id=UUID(owner["X-Company-ID"]),
                user_id=UUID(user["id"]),
                role_code="REVIEWER",
                status="ACTIVE",
                joined_at=datetime.now(UTC),
                version=1,
            )
        )
        session.commit()
    return {**owner, "Authorization": "Bearer " + token}


def close_period(client, owner, writer, review, period_id):
    run = request(client, writer, "/closing-runs", {"accounting_period_id": period_id})
    assert run.status_code == 201, run.text
    approval = request(
        client, review, f"/closing-runs/{run.json()['id']}/submit", {"reason": "review"}
    )
    assert approval.status_code == 200, approval.text
    approved = request(
        client, owner, f"/closing-approvals/{approval.json()['id']}/approve", {"reason": "approve"}
    )
    assert approved.status_code == 200, approved.text
    closed = request(
        client,
        owner,
        f"/closing-runs/{run.json()['id']}/close",
        {"approval_id": approval.json()["id"]},
    )
    assert closed.status_code == 200, closed.text
    return run.json()["id"]
