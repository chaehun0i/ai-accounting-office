"""Explicit race drill in a fresh disposable PostgreSQL test database."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

from sqlalchemy import text

from app.companies.application.service import CompanyService
from app.companies.infrastructure.unit_of_work import CompanySQLAlchemyUnitOfWork
from app.contracts.access_errors import VersionConflict
from app.core.database.session import create_session_factory
from tests.integration.test_identity_company_api import COMPANY, register


def test_concurrent_membership_changes_are_serialized(api_client, auth_service, db_engine):
    assert db_engine.url.database == "accounting_membership_race_test"
    auth, connection = auth_service
    assert connection.scalar(text("SELECT count(*) FROM companies")) == 0
    owner = register(api_client, "race-owner@example.com")
    company = api_client.post("/companies", headers=owner, json=COMPANY).json()
    base = f"/companies/{company['id']}"
    credentials = [owner]
    for email, role in [
        ("race-admin@example.com", "ADMIN"),
        ("race-member@example.com", "REVIEWER"),
    ]:
        invite = api_client.post(
            f"{base}/invitations", headers=owner, json={"email": email, "role_code": role}
        )
        assert invite.status_code == 201, invite.text
        actor = register(api_client, email)
        accepted = api_client.post(
            f"/invitations/{invite.json()['invite_token']}/accept", headers=actor
        )
        assert accepted.status_code == 200, accepted.text
        credentials.append(actor)
    principals = [
        auth.authenticate(header["Authorization"].removeprefix("Bearer ")) for header in credentials
    ]
    from uuid import UUID

    company_id = UUID(company["id"])
    connection.commit()
    service = CompanyService(lambda: CompanySQLAlchemyUnitOfWork(create_session_factory(db_engine)))
    barrier = Barrier(2)

    def mutate(index: int) -> str:
        barrier.wait(timeout=10)
        try:
            return service.change_membership(
                principals[index],
                company_id,
                principals[2].user_id,
                expected_version=1,
                role_code="VIEWER" if index == 0 else None,
                reason="동시 요청 검증",
                command_key=uuid4(),
            ).action
        except VersionConflict:
            return "STALE"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(mutate, (0, 1)))
    assert results.count("STALE") == 1
    audit = service.membership_changes(principals[0], company_id)
    assert len(audit) == 1 and audit[0].action in {"CHANGED", "REVOKED"}
    assert audit[0].action in results
    updated = next(
        member
        for member in service.list_members(principals[0], company_id)
        if member.user_id == principals[2].user_id
    )
    assert updated.version == 2
