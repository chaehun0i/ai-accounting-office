"""Tax preparation remains company-scoped and cannot become filing-ready without rules."""

from hashlib import sha256
from uuid import uuid4

from sqlalchemy.orm import Session

from app.accounting.templates.infrastructure.seed import seed_default_coa
from tests.integration.test_onboarding import setup


def test_profile_period_retry_and_blocked_preparation(api_client):
    registered = api_client.post(
        "/auth/register",
        json={"email": f"tax-{uuid4()}@example.com", "password": "StrongPassword!2026"},
    )
    assert registered.status_code == 201, registered.text
    headers = {"Authorization": f"Bearer {registered.json()['access_token']}"}
    created = api_client.post(
        "/companies",
        headers=headers,
        json={
            "company_name": "세무 준비 테스트",
            "business_number": "1234567890",
            "taxpayer_type": "CORPORATION",
            "opening_date": "2026-01-01",
            "address": "테스트 주소",
        },
    )
    assert created.status_code == 201, created.text
    headers["X-Company-ID"] = created.json()["id"]
    headers["Idempotency-Key"] = "tax-profile-1"
    profile = {
        "taxpayer_type": "CORPORATION",
        "tax_regime": "VAT_GENERAL",
        "effective_from": "2026-01-01",
        "source": "사업자 등록 자료",
    }
    first = api_client.post("/tax/profiles", headers=headers, json=profile)
    assert first.status_code == 201, first.text
    assert (
        api_client.post("/tax/profiles", headers=headers, json=profile).json()["id"]
        == first.json()["id"]
    )
    headers["Idempotency-Key"] = "tax-period-1"
    period = api_client.post(
        "/tax/periods",
        headers=headers,
        json={"tax_type": "VAT", "period_start": "2026-01-01", "period_end": "2026-01-31"},
    )
    assert period.status_code == 201, period.text
    result = api_client.get(f"/tax/periods/{period.json()['id']}/preparation", headers=headers)
    assert result.status_code == 200, result.text
    assert result.json()["ready_to_file"] is False
    assert {check["code"] for check in result.json()["checks"]} >= {
        "RULES_UNVERIFIED",
        "REVIEW_REQUIRED",
    }

    second = api_client.post(
        "/companies",
        headers=headers,
        json={
            "company_name": "다른 회사",
            "business_number": "9876543210",
            "taxpayer_type": "CORPORATION",
            "opening_date": "2026-01-01",
            "address": "테스트 주소",
        },
    )
    assert second.status_code == 201, second.text
    headers["X-Company-ID"] = second.json()["id"]
    assert (
        api_client.get(
            f"/tax/periods/{period.json()['id']}/preparation", headers=headers
        ).status_code
        == 404
    )


def test_vat_correction_keeps_only_latest_revision_in_preparation(api_client, auth_service):
    _, connection = auth_service
    with Session(connection, join_transaction_mode="create_savepoint") as seed:
        seed_default_coa(seed)
        seed.commit()
    headers, _ = setup(api_client)
    template = api_client.get("/account-templates", headers=headers).json()[0]
    initialized = api_client.post(
        "/accounting/initialize",
        headers=headers,
        json={"fiscal_year": 2026, "template_id": template["id"]},
    )
    assert initialized.status_code == 200, initialized.text
    transaction = api_client.post(
        "/transactions",
        headers=headers,
        json={
            "transaction_date": "2026-01-02",
            "accounting_date": "2026-01-02",
            "description": "매출",
            "amount": "110.0000",
            "direction": "INFLOW",
            "source_id": f"tax-sale-{uuid4()}",
        },
    )
    assert transaction.status_code == 201, transaction.text
    headers["Idempotency-Key"] = "vat-period"
    period = api_client.post(
        "/tax/periods",
        headers=headers,
        json={"tax_type": "VAT", "period_start": "2026-01-01", "period_end": "2026-01-31"},
    )
    assert period.status_code == 201, period.text
    path = f"/tax/periods/{period.json()['id']}/vat"
    payload = {
        "transaction_id": transaction.json()["id"],
        "tax_category": "TAXABLE",
        "supply_amount": "100.0000",
        "tax_amount": "10.0000",
        "deductible_status": "NOT_APPLICABLE",
        "reason_code": "SALE",
        "rule_reference": "수동 검토 대상",
    }
    headers["Idempotency-Key"] = "vat-fact-1"
    first = api_client.post(path, headers=headers, json=payload)
    assert first.status_code == 201, first.text
    assert api_client.post(path, headers=headers, json=payload).json()["id"] == first.json()["id"]
    headers["Idempotency-Key"] = "vat-fact-2"
    corrected = api_client.post(path, headers=headers, json={**payload, "reason_code": "CORRECTED"})
    assert corrected.status_code == 201, corrected.text
    assert corrected.json()["revision"] == 2
    preparation = api_client.get(f"/tax/periods/{period.json()['id']}/preparation", headers=headers)
    assert preparation.status_code == 200, preparation.text
    assert len(preparation.json()["vat_items"]) == 1
    assert preparation.json()["vat_items"][0]["id"] == corrected.json()["id"]
    assert preparation.json()["output_tax"] == "10.0000"
    assert preparation.json()["ready_to_file"] is False

    profile = api_client.post(
        "/tax/profiles",
        headers={**headers, "Idempotency-Key": "review-profile"},
        json={
            "taxpayer_type": "CORPORATION",
            "tax_regime": "VAT_GENERAL",
            "effective_from": "2026-01-01",
            "source": "합성 사업자 자료",
        },
    )
    assert profile.status_code == 201, profile.text
    period_id = period.json()["id"]
    base = f"/tax/periods/{period_id}/preparation"
    events = f"{base}/events"
    current = api_client.get(base, headers=headers).json()
    assert current["package_source_valid"] is True
    body = {"expected_digest": current["source_digest"]}
    assert (
        api_client.post(events, headers=headers, json={**body, "format": "CSV"}).status_code == 409
    )

    reviewer_email = "tax-reviewer@example.com"
    invite = api_client.post(
        f"/companies/{headers['X-Company-ID']}/invitations",
        headers=headers,
        json={"email": reviewer_email, "role_code": "TAX_REVIEWER"},
    )
    assert invite.status_code == 201, invite.text
    registered = api_client.post(
        "/auth/register",
        json={"email": reviewer_email, "password": "StrongPassword!2026"},
    )
    assert registered.status_code == 201, registered.text
    reviewer = {
        "Authorization": f"Bearer {registered.json()['access_token']}",
        "X-Company-ID": headers["X-Company-ID"],
        "Idempotency-Key": "tax-review",
    }
    accepted = api_client.post(
        f"/invitations/{invite.json()['invite_token']}/accept", headers=reviewer
    )
    assert accepted.status_code == 200, accepted.text
    reviewed = api_client.post(events, headers=reviewer, json=body)
    assert reviewed.status_code == 201, reviewed.text
    assert api_client.post(events, headers=reviewer, json=body).json() == reviewed.json()
    files = {}
    for fmt, signature in (("CSV", b""), ("PDF", b"%PDF"), ("XLSX", b"PK")):
        package_headers = {**headers, "Idempotency-Key": f"review-package-{fmt}"}
        command = {**body, "format": fmt}
        generated = api_client.post(events, headers=package_headers, json=command)
        assert generated.status_code == 201, generated.text
        assert (
            api_client.post(events, headers=package_headers, json=command).json()
            == generated.json()
        )
        event = generated.json()
        download_path = f"/tax/preparation/packages/{event['id']}/download"
        downloaded = api_client.get(download_path, headers=headers)
        assert downloaded.status_code == 200, downloaded.text
        assert downloaded.content.startswith(signature)
        assert sha256(downloaded.content).hexdigest() == event["file_sha256"]
        files[fmt] = download_path, downloaded.content
    assert corrected.json()["id"].encode() in files["CSV"][1]
    assert "세무신고용 확정 서식이 아닌 검토자료".encode() in files["CSV"][1]
    assert len(api_client.get(events, headers=headers).json()) == 4

    next_fact = api_client.post(
        path,
        headers={**headers, "Idempotency-Key": "new-source"},
        json={**payload, "reason_code": "UPDATED"},
    )
    assert next_fact.status_code == 201, next_fact.text
    stale = api_client.post(
        events,
        headers={**headers, "Idempotency-Key": "stale"},
        json={**body, "format": "CSV"},
    )
    assert stale.status_code == 409, stale.text
    download_path, content = files["CSV"]
    assert api_client.get(download_path, headers=headers).content == content
    assert (
        api_client.get(download_path, headers={**headers, "X-Company-ID": str(uuid4())}).status_code
        == 404
    )
