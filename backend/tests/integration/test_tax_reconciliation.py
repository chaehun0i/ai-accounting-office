"""은행 대사 전후의 세무 검토와 실제 파일을 검증한다."""

from decimal import Decimal
from io import BytesIO
from uuid import uuid4

from openpyxl import load_workbook
from sqlalchemy import text

from app.core.digests import digest
from app.tax import handoff
from app.tools.tax_preparation import definition
from tests.integration.test_agent_reporting_tools import runtime_for
from tests.integration.test_bank_reconciliation import command, prepare_bank, target
from tests.integration.test_tax_payment_evidence import invite_tax_reviewer


def test_tax_reconciliation(api_client, auth_service, db_engine, monkeypatch):
    owner, writer, payload = prepare_bank(api_client, auth_service)
    transaction = target(api_client, writer)
    key = str(uuid4())
    result = command(api_client, writer, "/bank-statements/imports", payload, key)
    assert result.status_code == 200, result.text
    statement = result.json()
    assert command(api_client, writer, "/bank-statements/imports", payload, key).json() == statement
    candidates = api_client.post(
        f"/bank-statements/{statement['id']}/match-candidates", headers=writer
    )
    assert candidates.status_code == 200, candidates.text
    candidate = next(c for c in candidates.json() if c["target_id"] == transaction["id"])
    match = command(
        api_client,
        writer,
        "/reconciliations",
        {
            "lines": [
                {
                    "source_type": "BANK",
                    "source_id": candidate["source_id"],
                    "target_type": candidate["target_type"],
                    "target_id": candidate["target_id"],
                    "amount": "100",
                    "source_version": candidate["source_version"],
                    "target_version": candidate["target_version"],
                }
            ]
        },
    )
    assert match.status_code == 201, match.text
    match = match.json()

    def create(url, **data):
        res = command(api_client, owner, url, data)
        assert res.status_code == 201, res.text
        return res.json()

    create(
        "/tax/profiles",
        taxpayer_type="CORPORATION",
        tax_regime="VAT_GENERAL",
        effective_from="2026-01-01",
        source="합성 검증",
    )
    period = create(
        "/tax/periods", tax_type="VAT", period_start="2026-01-01", period_end="2026-01-31"
    )
    path = "/tax/periods/" + period["id"]
    fact = create(
        path + "/vat",
        transaction_id=transaction["id"],
        tax_category="TAXABLE",
        supply_amount="90",
        tax_amount="10",
        deductible_status="NOT_APPLICABLE",
        reason_code="SALE",
        rule_reference="검토",
    )
    base = path + "/preparation"
    events = base + "/events"

    def source():
        response = api_client.get(base, headers=owner)
        assert response.status_code == 200, response.text
        result = response.json()
        assert Decimal(result["sales_supply"]) == 90 and Decimal(result["output_tax"]) == 10
        return result

    draft = source()
    assert {"FINANCE_PENDING", "FINANCE_OPEN", "CARD_UNAVAILABLE"} <= {
        v["code"] for v in draft["checks"]
    }
    reviewer = invite_tax_reviewer(api_client, owner)
    assert (
        command(
            api_client, reviewer, events, dict(expected_digest=draft["source_digest"])
        ).status_code
        == 201
    )
    reply = command(
        api_client,
        writer,
        f"/reconciliations/{match['id']}/confirm",
        {"expected_version": match["version"]},
    )
    assert reply.status_code == 200, reply.text
    final = source()
    assert final["source_digest"] != draft["source_digest"]
    assert (
        command(
            api_client, owner, events, dict(expected_digest=draft["source_digest"], format="CSV")
        ).status_code
        == 409
    )
    sheets = {v["title"]: v["rows"] for v in final["sheets"]}
    (row,) = sheets["은행·카드 원천"]
    assert list(map(Decimal, row[4:7])) == [100, 100, 0]
    assert row[8] == "MATCHED"
    assert sheets["대사 연결 이력"][0][-1] == fact["id"]
    limited = api_client.get(base, headers=reviewer).json()
    assert limited["source_digest"] == final["source_digest"] and limited["sheets"] == []
    runtime = runtime_for(api_client, auth_service[1], db_engine)
    runtime.registry.register(definition(api_client.app.state.services.tax))
    preview = api_client.get(
        "/agent/queries/tax-preparation", params={"period_id": period["id"]}, headers=owner
    ).json()["data"]
    assert (
        "은행·카드 원천" in preview["coverage"]
        and preview["source_digest"] == final["source_digest"]
    )
    body = dict(expected_digest=final["source_digest"])
    assert command(api_client, owner, events, {**body, "format": "CSV"}).status_code == 409
    assert command(api_client, reviewer, events, body).status_code == 201
    # 별도 연결에서 같은 회사의 대사 변경만 직렬화되는지 실제 잠금으로 확인한다.
    render = handoff.render

    def guarded_render(document, fmt):
        with db_engine.connect() as other:
            for company, available in ((owner["X-Company-ID"], False), (uuid4(), True)):
                lock_key = int.from_bytes(
                    bytes.fromhex(digest(["bank-reconciliation", str(company)]))[:8], signed=True
                )
                assert (
                    other.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": lock_key})
                    is available
                )
        return render(document, fmt)

    monkeypatch.setattr(handoff, "render", guarded_render)
    for fmt in ("CSV", "PDF", "XLSX"):
        retry_key = str(uuid4())
        request = {**body, "format": fmt}
        first = command(api_client, owner, events, request, retry_key)
        assert first.status_code == 201, first.text
        event = first.json()
        assert command(api_client, owner, events, request, retry_key).json()["id"] == event["id"]
        assert event["includes_reconciliation"]
        url = f"/tax/preparation/packages/{event['id']}/download"
        assert api_client.get(url, headers=reviewer).status_code == 403
        data = api_client.get(url, headers=owner).content
        if fmt == "CSV":
            assert match["id"].encode() in data and b"receipt" not in data
        elif fmt == "XLSX":
            assert list(load_workbook(BytesIO(data))["대사 연결 이력"].values)[1][-1] == fact["id"]
        else:
            import re
            import zlib
            from base64 import a85decode

            from reportlab.lib.rl_accel import escapePDF

            streams = re.findall(rb"\bstream\r?\n(.*?)endstream", data, re.S)
            pages = b"".join(zlib.decompress(a85decode(st.strip(), adobe=True)) for st in streams)
            assert escapePDF("은행·카드 원천".encode("utf-16-be")).encode("latin1") in pages
    removed = command(
        api_client,
        writer,
        f"/reconciliations/{match['id']}/unmatch",
        {"expected_version": reply.json()["version"], "reason": "검증 해제"},
    )
    assert removed.status_code == 200, removed.text
    reopened = source()
    assert reopened["source_digest"] != final["source_digest"]
    assert "FINANCE_RELEASED" in {v["code"] for v in reopened["checks"]}
    assert command(api_client, owner, events, {**body, "format": "CSV"}).status_code == 409
    assert api_client.get(url, headers=owner).content == data
    later = create(
        "/tax/periods", tax_type="VAT", period_start="2026-02-01", period_end="2026-02-28"
    )
    result = api_client.get(f"/tax/periods/{later['id']}/preparation", headers=owner).json()
    assert "BANK_UNAVAILABLE" in {v["code"] for v in result["checks"]}
