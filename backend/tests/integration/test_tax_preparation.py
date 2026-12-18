"""세무자료의 회사 격리와 검증된 규칙 없이는 신고 준비를 완료할 수 없다는 조건을 확인한다."""

from hashlib import sha256
from uuid import uuid4

from sqlalchemy.orm import Session

from app.accounting.templates.infrastructure.seed import seed_default_coa
from app.tax.handoff import TaxHandoff
from app.tools.tax_preparation import definition, package_definition
from tests.integration.test_agent_reporting_tools import runtime_for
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


def test_vat_correction_keeps_only_latest_revision_in_preparation(
    api_client, auth_service, db_engine
):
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
    payload["rule_reference"] = "=UNTRUSTED_REFERENCE()"
    headers["Idempotency-Key"] = "vat-fact-1"
    outdated = api_client.post(
        path, headers=headers, json={**payload, "expected_transaction_version": 2}
    )
    assert outdated.status_code == 409
    payload["expected_transaction_version"] = transaction.json()["version"]
    first = api_client.post(path, headers=headers, json=payload)
    assert first.status_code == 201, first.text
    assert api_client.post(path, headers=headers, json=payload).json()["id"] == first.json()["id"]
    headers["Idempotency-Key"] = "vat-fact-2"
    # 최초 등록과 달리 정정에는 담당자가 실제로 검토한 차수가 필요하다.
    missing = api_client.post(path, headers=headers, json=payload)
    assert missing.status_code == 409
    payload["expected_fact_revision"] = first.json()["revision"]
    corrected = api_client.post(path, headers=headers, json={**payload, "reason_code": "CORRECTED"})
    assert corrected.status_code == 201, corrected.text
    assert corrected.json()["revision"] == 2
    # 다른 요청 키로 이전 차수를 다시 저장하면 먼저 끝난 정정을 덮어쓰게 된다.
    stale_edit = api_client.post(
        path, headers={**headers, "Idempotency-Key": "other-edit"}, json=payload
    )
    assert stale_edit.status_code == 409
    # 응답 유실로 같은 요청을 재전송한 경우에는 새 차수 대신 기존 결과를 돌려준다.
    replay = api_client.post(path, headers=headers, json={**payload, "reason_code": "CORRECTED"})
    assert replay.json() == corrected.json()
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
    assert current["candidates"][0]["id"] == transaction.json()["id"]
    runtime = runtime_for(api_client, connection, db_engine)
    services = api_client.app.state.services
    runtime.registry.register(definition(services.tax))
    runtime.registry.register(
        package_definition(TaxHandoff(services.tax, services.report_center.storage))
    )
    preview = api_client.get(
        "/agent/queries/tax-preparation", params={"period_id": period_id}, headers=headers
    )
    assert preview.status_code == 200, preview.text
    missing_evidence = next(
        c for c in preview.json()["data"]["checks"] if c["code"] == "EVIDENCE_MISSING"
    )
    assert missing_evidence["source_id"] == corrected.json()["id"]
    assert "증빙" in missing_evidence["guidance"]
    assert preview.json()["data"]["source_digest"] == current["source_digest"]
    assert api_client.get(events, headers=headers).json() == []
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
    assert api_client.get(base, headers=reviewer).json()["candidates"] == []
    assert api_client.post(events, headers=headers, json=body).status_code == 409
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
    # 실제 다운로드한 파일을 열어 세 가지 형식의 전달 내용과 원천을 비교한다.
    import csv
    from decimal import Decimal
    from io import BytesIO, StringIO

    from openpyxl import load_workbook

    records = list(csv.DictReader(StringIO(files["CSV"][1].decode())))
    assert all(None not in r and None not in r.values() for r in records)
    (detail,) = [r for r in records if r["행 유형"] == "상세"]
    assert detail["사실 ID"] == corrected.json()["id"] and detail["차수"] == "2"
    assert detail["거래 ID"] == payload["transaction_id"]
    assert "EVIDENCE_MISSING" in detail["관련 검사 코드"]
    assert Decimal(detail["공급가액"]) == Decimal(current["sales_supply"]) == 100
    assert Decimal(detail["세액"]) == Decimal(current["output_tax"]) == 10
    assert any(
        r["항목"] == "EVIDENCE_MISSING" and r["확인 사항"] == missing_evidence["guidance"]
        for r in records
    )
    assert b"UNTRUSTED_REFERENCE" not in files["CSV"][1]
    book = load_workbook(BytesIO(files["XLSX"][1]))
    columns, values = book["부가세 거래"].values
    assert all(detail[k] == (v or "") for k, v in zip(columns, values, strict=True))
    assert any(row[0] == "EVIDENCE_MISSING" for row in book["전달 체크리스트"].values)
    assert all(cell.data_type != "f" for sheet in book for row in sheet for cell in row)
    assert api_client.get(files["CSV"][0]).status_code == 401
    assert files["PDF"][1].rstrip().endswith(b"%%EOF")
    # ReportLab의 CID 글꼴 문자열을 실제 PDF 페이지 스트림에서 확인한다.
    import re
    import zlib
    from base64 import a85decode

    from reportlab.lib.rl_accel import escapePDF

    streams = re.findall(rb"\bstream\r?\n(.*?)endstream", files["PDF"][1], re.S)
    pages = b"".join(zlib.decompress(a85decode(s.strip(), adobe=True)) for s in streams)
    for value in ("전달 체크리스트", "EVIDENCE_MISSING", current["source_digest"], "100.0000"):
        assert escapePDF(value.encode("utf-16-be")).encode("latin1") in pages
    assert "세무신고용 확정 서식이 아닌 검토자료".encode() in files["CSV"][1]
    assert len(api_client.get(events, headers=headers).json()) == 4

    action = "/agent/actions/tax-preparation-package"
    request = {**body, "period_id": period_id, "format": "CSV"}
    agent_headers = {**headers, "Idempotency-Key": "agent-package"}
    assert api_client.post(action, headers=agent_headers, json=request).status_code == 422
    request["confirmed"] = True
    package = api_client.post(action, headers=agent_headers, json=request)
    assert package.status_code == 200, package.text
    assert api_client.post(action, headers=agent_headers, json=request).json() == package.json()
    traces = api_client.get(base + "/traces", headers=headers).json()
    assert len(traces) == 2
    assert {row["package_id"] for row in traces} == {None, package.json()["data"]["id"]}
    assert all(row["source_digest"] == current["source_digest"] for row in traces)
    foreign = {**headers, "X-Company-ID": str(uuid4())}
    assert api_client.get(base + "/traces", headers=foreign).status_code == 404
    agent_path = f"/tax/preparation/packages/{package.json()['data']['id']}/download"
    assert api_client.get(agent_path, headers=foreign).status_code == 404
    agent_download = api_client.get(agent_path, headers=headers)
    assert agent_download.status_code == 200
    assert sha256(agent_download.content).hexdigest() == package.json()["data"]["file_sha256"]

    payee = api_client.post(
        "/counterparties",
        headers=headers,
        json={
            "display_name": "지급처",
            "legal_name": "지급처",
            "roles": [{"role_code": "PAYEE", "effective_from": "2026-01-01"}],
        },
    )
    assert payee.status_code == 201, payee.text
    payment = api_client.post(
        "/transactions",
        headers=headers,
        json={
            "transaction_date": "2026-02-01",
            "accounting_date": "2026-02-01",
            "description": "지급",
            "amount": "88.1234",
            "direction": "OUTFLOW",
            "counterparty_id": payee.json()["id"],
            "source_id": f"payment-{uuid4()}",
        },
    )
    assert payment.status_code == 201, payment.text
    withholding = api_client.post(
        "/tax/periods",
        headers={**headers, "Idempotency-Key": "payment-period"},
        json={"tax_type": "WITHHOLDING", "period_start": "2026-02-01", "period_end": "2026-02-28"},
    )
    assert withholding.status_code == 201, withholding.text
    target = f"/tax/periods/{withholding.json()['id']}"
    candidates = api_client.get(target + "/preparation", headers=headers).json()["candidates"]
    assert [item["id"] for item in candidates] == [payment.json()["id"]]
    fact = api_client.post(
        target + "/withholding",
        headers={**headers, "Idempotency-Key": "payment-fact"},
        json={
            "transaction_id": candidates[0]["id"],
            "expected_transaction_version": candidates[0]["version"],
            "payee_id": candidates[0]["counterparty_id"],
            "income_type": "OTHER_INCOME",
            "gross_amount": "100.1234",
            "taxable_base": "100",
            "withholding_tax": "11",
            "local_tax": "1",
            "rule_reference": "합성자료",
        },
    )
    assert fact.status_code == 201, fact.text
    snapshot = api_client.get(target + "/preparation", headers=headers).json()
    assert snapshot["net_payments"] == "88.1234"
    assert not snapshot["ready_to_file"]
    assert "PAYMENT_COMPLETENESS_UNVERIFIED" in {c["code"] for c in snapshot["checks"]}
    payment_body = {"expected_digest": snapshot["source_digest"]}
    payment_events = target + "/preparation/events"
    review = api_client.post(
        payment_events, headers={**reviewer, "Idempotency-Key": "payment-review"}, json=payment_body
    )
    assert review.status_code == 201, review.text
    export = api_client.post(
        payment_events,
        headers={**headers, "Idempotency-Key": "payment-export"},
        json={**payment_body, "format": "CSV"},
    )
    assert export.status_code == 201, export.text
    data = api_client.get(
        f"/tax/preparation/packages/{export.json()['id']}/download", headers=headers
    )
    assert data.status_code == 200 and b"88.1234" in data.content
    assert b"PAYMENT_COMPLETENESS_UNVERIFIED" in data.content
    (payment_row,) = [
        r for r in csv.DictReader(StringIO(data.content.decode())) if r["행 유형"] == "상세"
    ]
    assert payment_row["사실 ID"] == fact.json()["id"]
    assert Decimal(payment_row["순지급"]) == Decimal("88.1234")
    assert Decimal(payment_row["과세표준"]) == Decimal(fact.json()["taxable_base"])
    assert str(fact.json()["payee_id"]).encode() not in data.content

    next_fact = api_client.post(
        path,
        headers={**headers, "Idempotency-Key": "new-source"},
        json={**payload, "reason_code": "UPDATED", "expected_fact_revision": 2},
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
