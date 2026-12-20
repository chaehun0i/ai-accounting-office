"""전용 회사의 기표 원천부터 월말 상각과 독립 승인, 마감까지 검증한다."""

from decimal import Decimal
from uuid import uuid4

from tests.integration.closing_steps import close_period, reviewer
from tests.integration.test_business_document_concurrency import (
    isolated_document_client as isolated_document_client,
)
from tests.integration.test_business_document_concurrency import (
    parallel,
)
from tests.integration.test_finance_flow import post_journal
from tests.integration.test_journal_flow import command


def test_asset_month(isolated_document_client):
    # 2개 독립 연결이 같은 기표 원천에 접근하도록 기존 재무 테스트용 격리 DB를 재사용한다.
    c, (owner, writer, payload, _, _, connection) = isolated_document_client
    review = reviewer(c, owner, connection)
    period = payload["accounting_period_id"]
    path = "/fixed-assets/reconciliation/" + period

    def report():
        response = c.get(path, headers=writer)
        assert response.status_code == 200, response.text
        return response.json()

    def send(url, data, key):
        return c.post(url, headers={**writer, "Idempotency-Key": key}, json=data)

    def account(code, kind):
        r = c.post(
            "/accounts",
            headers=writer,
            json={"account_code": code, "account_name": code, "account_type": kind},
        )
        assert r.status_code == 201, r.text
        return r.json()["id"]

    cost = account("EQUIPMENT", "ASSET")
    acc = account("ACCUMULATED", "ASSET")
    expense = account("DEPRECIATION", "EXPENSE")
    cash = next(
        a["id"]
        for a in c.get("/accounts", headers=writer).json()
        if a["account_name"] == "현금및현금성자산"
    )
    acq = post_journal(
        c,
        owner,
        writer,
        payload,
        [
            {"account_id": cost, "debit_amount": "1200"},
            {"account_id": cash, "credit_amount": "1200"},
        ],
    )
    policy = {"effective_from": "2026-01-01", "proration": "MONTHLY", "acquisition_month": "FULL"}
    result = send("/fixed-assets/policies", policy, "policy")
    assert result.status_code == 201, result.text
    before = report()
    asset = {
        "expected_version": acq["version"],
        "asset_code": "FA1",
        "asset_name": "설비",
        "asset_class": "기계",
        "acquisition_date": payload["entry_date"],
        "in_service_date": payload["entry_date"],
        "acquisition_cost": "1200",
        "residual_value": "120",
        "useful_life_months": 12,
        "asset_account_id": cost,
        "accumulated_account_id": acc,
        "expense_account_id": expense,
        "acquisition_journal_id": acq["id"],
    }
    assert send("/fixed-assets", {**asset, "acquisition_cost": "1199"}, "wrong").is_error
    attempts = parallel(lambda _: send("/fixed-assets", asset, "register"))
    assert attempts[0].json() == attempts[1].json()
    saved = attempts[0]
    assert saved.status_code == 201, saved.text
    assert send("/fixed-assets", asset, "register").json() == saved.json()
    assert send("/fixed-assets", asset, "again").status_code == 409
    assert c.get(path, headers={**writer, "X-Company-ID": str(uuid4())}).status_code in (403, 404)
    data = {
        "period_id": period,
        "expected_version": before["period_version"],
        "expected_digest": before["digest"],
    }
    assert send("/depreciation-runs", data, "stale").status_code == 409
    data["expected_digest"] = report()["digest"]
    attempts = parallel(lambda i: send("/depreciation-runs", data, f"run-{i}"))
    assert sorted(r.status_code for r in attempts) == [201, 409]
    index = next(i for i, r in enumerate(attempts) if r.status_code == 201)
    run = attempts[index]
    assert run.status_code == 201, run.text
    assert send("/depreciation-runs", data, f"run-{index}").json() == run.json()
    assert send("/depreciation-runs", data, "different").status_code == 409
    assert report()["issues"] == ["DEPRECIATION_PENDING"]
    tax = c.post(
        "/tax/periods",
        headers={**owner, "Idempotency-Key": "vat-period"},
        json={"tax_type": "VAT", "period_start": "2026-01-01", "period_end": "2026-01-31"},
    )
    assert tax.status_code == 201, tax.text
    base = "/tax/periods/" + tax.json()["id"] + "/preparation"
    pending = c.get(base, headers=owner).json()
    assert "DEPRECIATION_PENDING" in {c["code"] for c in pending["checks"]}
    assert pending["sheets"][0]["rows"][0][12] == "미확인"
    url = "/journals/" + run.json()["lines"][0]["proposed_journal_id"]
    j = c.get(url, headers=writer).json()
    for actor, action in [
        (writer, "submit"),
        (writer, "request-review"),
        (owner, "approve"),
        (owner, "post"),
    ]:
        if action == "approve":
            assert command(c, writer, j, action).is_error
        res = command(c, actor, j, action)
        assert res.status_code == 200, res.text
        j = res.json()
    assert send("/fixed-assets", {**asset, "asset_code": "CHANGED"}, "register").status_code == 409
    final = report()
    assert not final["issues"] and not final["differences"]
    assert final["rows"][0]["carrying"] == "1110.0000"
    assert c.get("/journals/" + acq["id"], headers=writer).json() == acq
    export_path = path + "/download"
    args = {"format": "CSV", "expected_digest": final["report_digest"]}
    assert c.get(export_path, headers=writer, params=args).status_code == 409
    close_period(c, owner, writer, review, period)
    assert report()["status"] == "CLOSED"
    assert send("/fixed-assets", asset, "locked").json()["code"] == "PERIOD_NOT_OPEN"

    # 마감 버전이 달라졌으므로 마감 전에 열어 둔 화면의 요청은 거부한다.
    assert c.get(export_path, headers=writer, params=args).status_code == 409
    args["expected_digest"] = report()["report_digest"]
    assert c.get(export_path, headers=review, params=args).status_code == 403
    for fmt in ("XLSX", "PDF", "CSV"):
        exported = c.get(export_path, headers=writer, params={**args, "format": fmt})
        assert exported.status_code == 200, exported.text[:100]
        if fmt == "CSV":
            assert args["expected_digest"] in exported.text and "1110.0000" in exported.text
            assert acq["id"] in exported.text and j["id"] in exported.text
        else:
            assert exported.content.startswith(b"PK" if fmt == "XLSX" else b"%PDF")
    final_tax = c.get(base, headers=owner).json()
    assert final_tax["source_digest"] != pending["source_digest"]
    (row,) = final_tax["sheets"][0]["rows"]
    assert row[7] == acq["id"] and row[13] == j["id"]
    assert row[12] == "90.0000" and row[16] == "1110.0000" and row[17] == "일치"
    assert Decimal(final_tax["purchase_supply"]) == 0
    link = "/tax/periods/" + tax.json()["id"] + "/asset-periods"
    assert c.get(link, headers=writer).status_code == 403
    assert c.get(link, headers=owner).json() == [
        {"id": period, "status": "CLOSED", "end_date": "2026-01-31"}
    ]

    # 동일 취득·상각 전표를 장부 검토 시산표와 대조한다.
    def create(url, data):
        res = c.post(url, headers={**owner, "Idempotency-Key": str(uuid4())}, json=data)
        assert res.status_code == 201, res.text
        return res.json()

    create(
        "/tax/profiles",
        dict(
            taxpayer_type="CORPORATION",
            tax_regime="VAT_GENERAL",
            effective_from="2026-01-01",
            source="합성 검증",
        ),
    )
    for kind in ("INCOME", "CORPORATE"):
        book = create(
            "/tax/periods", dict(tax_type=kind, period_start="2026-01-01", period_end="2026-02-28")
        )
        route = f"/tax/periods/{book['id']}/preparation"
        response = c.get(route, headers=owner)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["package_source_valid"] == (kind == "CORPORATE")
        assert result["net_payments"] is None
        assert "BOOK_PROVISIONAL" in {check["code"] for check in result["checks"]}
        sheets = {s["title"]: s["rows"] for s in result["sheets"]}
        assert Decimal(dict(sheets["장부 요약"])["장부 손익"]) == -90
        assert sheets["자산 취득·상각"][0] == row
        assert sheets["자산 취득·상각"][-1][16] == "1110.0000"
        assert c.get(route, headers=writer).status_code == 403

    # 장부 명세가 들어간 실제 파일에 취득 및 상각 근거가 존재하는지 확인한다.
    from io import BytesIO

    from openpyxl import load_workbook

    from tests.integration.test_tax_payment_evidence import invite_tax_reviewer

    checker = invite_tax_reviewer(c, owner)
    body = {"expected_digest": result["source_digest"]}
    checked = c.post(route + "/events", headers=checker, json=body)
    assert checked.status_code == 201, checked.text
    package = create(route + "/events", {**body, "format": "XLSX"})
    download = "/tax/preparation/packages/" + package["id"] + "/download"
    assert c.get(download, headers=checker).status_code == 403
    book_file = load_workbook(BytesIO(c.get(download, headers=owner).content))
    assert list(book_file["자산 취득·상각"].values)[1][13] == j["id"]
