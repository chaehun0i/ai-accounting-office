"""원장과 연결된 세무자료의 정산 근거와 독립 검토를 검증한다."""

from decimal import Decimal
from hashlib import sha256
from io import BytesIO
from uuid import uuid4

from openpyxl import load_workbook

from tests.integration.test_finance_allocations import (
    allocate,
    confirm,
    finance_setup,
    make_record,
    post_journal,
    recognize,
)


def test_payment_scope(api_client, auth_service, db_engine):
    owner, writer, payload, accounts, cp, connection = finance_setup(api_client, auth_service)
    headers = dict(owner)
    response = api_client.post(
        "/transactions",
        headers=writer,
        json={
            "transaction_date": "2026-01-02",
            "accounting_date": "2026-01-02",
            "description": "증빙 연결 매출",
            "amount": "110.0000",
            "direction": "INFLOW",
            "source_type": "SALES",
            "source_system": "IMPORT",
            "source_id": "source-1",
            "counterparty_id": cp,
        },
    )
    assert response.status_code == 201, response.text
    transaction = response.json()
    journal = post_journal(
        api_client,
        owner,
        writer,
        {
            **payload,
            "source_type": "TRANSACTION",
            "source_transaction_id": transaction["id"],
        },
        [
            {"account_id": accounts["매출채권"], "counterparty_id": cp, "debit_amount": "110.0000"},
            {"account_id": accounts["매출"], "credit_amount": "110.0000"},
        ],
    )
    target = recognize(api_client, writer, journal, "AR")

    path_record, record = make_record(
        api_client, owner, writer, payload, accounts, cp, "AR", 80, 60
    )
    draft = allocate(api_client, writer, path_record, record, [(target, 60)])
    tx = transaction
    headers["Idempotency-Key"] = "vat-period"
    period = api_client.post(
        "/tax/periods",
        headers=headers,
        json={"tax_type": "VAT", "period_start": "2026-01-01", "period_end": "2026-01-31"},
    )
    assert period.status_code == 201, period.text
    path = f"/tax/periods/{period.json()['id']}/vat"
    payload = {
        "transaction_id": tx["id"],
        "tax_category": "TAXABLE",
        "supply_amount": "100.0000",
        "tax_amount": "10.0000",
        "deductible_status": "NOT_APPLICABLE",
        "reason_code": "SALE",
        "rule_reference": "수동 검토 대상",
    }

    headers["Idempotency-Key"] = "vat-source"
    fact = api_client.post(path, headers=headers, json=payload)
    assert fact.status_code == 201, fact.text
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

    assert "PAYMENT_DRAFT" in current["payment_proofs"][0]["issues"]
    body = {"expected_digest": current["source_digest"]}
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
    assert api_client.get(base, headers=reviewer).json()["candidates"] == []
    assert api_client.post(events, headers=headers, json=body).status_code == 409
    reviewed = api_client.post(events, headers=reviewer, json=body)
    assert reviewed.status_code == 201, reviewed.text
    assert api_client.post(events, headers=reviewer, json=body).json() == reviewed.json()

    assert api_client.get(base, headers=reviewer).json()["payment_proofs"] == []
    result = confirm(api_client, writer, path_record, draft)
    assert result.is_success, result.text
    fresh = api_client.get(base, headers=headers).json()
    assert fresh["source_digest"] != current["source_digest"]
    (proof,) = fresh["payment_proofs"]
    assert Decimal(proof["allocated"]) == 60 and Decimal(proof["outstanding"]) == 50
    assert Decimal(proof["unapplied"]) == 20
    assert {"PAYMENT_PARTIAL", "PAYMENT_UNAPPLIED"} <= set(proof["issues"])
    assert (
        api_client.post(
            events,
            headers={**headers, "Idempotency-Key": str(uuid4())},
            json={**body, "format": "CSV"},
        ).status_code
        == 409
    )
    body = {"expected_digest": fresh["source_digest"]}
    assert (
        api_client.post(
            events, headers={**reviewer, "Idempotency-Key": str(uuid4())}, json=body
        ).status_code
        == 201
    )
    from app.tools.tax_preparation import definition
    from tests.integration.test_agent_reporting_tools import runtime_for

    runtime = runtime_for(api_client, connection, db_engine)
    services = api_client.app.state.services
    runtime.registry.register(definition(services.tax))
    preview = api_client.get(
        "/agent/queries/tax-preparation", params={"period_id": period_id}, headers=headers
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["data"]["source_digest"] == fresh["source_digest"]
    assert "PAYMENT_PARTIAL" in {v["code"] for v in preview.json()["data"]["checks"]}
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

        assert event["includes_settlements"]
        assert api_client.get(download_path, headers=reviewer).status_code == 403
    assert record["id"].encode() in files["CSV"][1]
    assert "정산 근거" in load_workbook(BytesIO(files["XLSX"][1])).sheetnames
    # ReportLab의 CID 글꼴 문자열을 실제 PDF 페이지 스트림에서 확인한다.
    import re
    import zlib
    from base64 import a85decode

    from reportlab.lib.rl_accel import escapePDF

    streams = re.findall(rb"\bstream\r?\n(.*?)endstream", files["PDF"][1], re.S)
    pages = b"".join(zlib.decompress(a85decode(s.strip(), adobe=True)) for s in streams)
    for value in ("정산 연결", "PAYMENT_PARTIAL", "60.0000"):
        assert escapePDF(value.encode("utf-16-be")).encode("latin1") in pages
    assert record["id"] in str(list(load_workbook(BytesIO(files["XLSX"][1]))["정산 근거"].values))
