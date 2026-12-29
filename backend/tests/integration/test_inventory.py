"""전용 회사의 기표 원천부터 재고 수불과 독립 승인, 마감까지 검증한다."""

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


def test_inventory_month(isolated_document_client):
    # 2개 독립 연결이 같은 기표 원천에 접근하도록 기존 재무 테스트용 격리 DB를 재사용한다.
    c, (owner, writer, payload, _, _, connection) = isolated_document_client
    review = reviewer(c, owner, connection)
    period = payload["accounting_period_id"]
    params = {"start": "2026-01-01", "end": "2026-01-31"}

    def report():
        result = c.get("/inventory/valuation", params=params, headers=writer)
        assert result.status_code == 200, result.text
        return result.json()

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

    cost = account("STOCK", "ASSET")
    expense = account("COGS", "EXPENSE")
    sales = account("SALE", "REVENUE")
    cash = next(
        a["id"]
        for a in c.get("/accounts", headers=writer).json()
        if a["account_name"] == "현금및현금성자산"
    )
    warehouse = send("/warehouses", {"code": "MAIN", "name": "본점"}, "warehouse")
    assert warehouse.status_code == 201, warehouse.text
    item = send(
        "/inventory/items",
        dict(
            code="SKU",
            name="상품",
            unit="개",
            method="FIFO",
            inventory_account_id=cost,
            cost_account_id=expense,
        ),
        "item",
    )
    assert item.status_code == 201, item.text

    def posted(debit, credit, amount):
        return post_journal(
            c,
            owner,
            writer,
            payload,
            [
                {"account_id": debit, "debit_amount": amount},
                {"account_id": credit, "credit_amount": amount},
            ],
            str(uuid4()),
        )

    buy = posted(cost, cash, "1200")
    sale = posted(cash, sales, "800")
    path = "/inventory/movements"
    receipt = dict(
        item_id=item.json()["id"],
        warehouse_id=warehouse.json()["id"],
        quantity="12",
        source_id=buy["id"],
        kind="RECEIPT",
        expected_version=buy["version"],
    )
    assert "INVENTORY_GL_MISMATCH" in report()["issues"]
    r = send(path, receipt, "receipt")
    assert r.status_code == 201, r.text
    assert send(path, receipt, "receipt").json() == r.json()
    assert send(path, receipt, "duplicate").status_code == 409
    assert c.get(
        "/inventory/valuation", params=params, headers={**writer, "X-Company-ID": str(uuid4())}
    ).status_code in (403, 404)
    before = report()
    from tests.integration.test_tax_payment_evidence import invite_tax_reviewer

    def tax_create(url, **data):
        response = c.post(url, headers={**owner, "Idempotency-Key": str(uuid4())}, json=data)
        assert response.status_code == 201, response.text
        return response.json()

    tax_create(
        "/tax/profiles",
        taxpayer_type="CORPORATION",
        tax_regime="VAT_GENERAL",
        effective_from="2026-01-01",
        source="재고 검증",
    )
    tax_period = tax_create(
        "/tax/periods", tax_type="CORPORATE", period_start=params["start"], period_end=params["end"]
    )
    tax_path = f"/tax/periods/{tax_period['id']}/preparation"
    checker = invite_tax_reviewer(c, owner)

    def tax_report():
        response = c.get(tax_path, headers=owner)
        assert response.status_code == 200, response.text
        return response.json()

    old_tax = tax_report()
    assert (
        c.post(
            tax_path + "/events",
            headers=checker,
            json={"expected_digest": old_tax["source_digest"]},
        ).status_code
        == 201
    )

    issue = {
        **receipt,
        "source_id": sale["id"],
        "expected_version": sale["version"],
        "kind": "ISSUE",
        "quantity": "7",
    }
    assert (
        send(path, {**issue, "quantity": "13"}, "over").json()["code"]
        == "INVENTORY_NEGATIVE_NOT_ALLOWED"
    )
    other = posted(cash, sales, "900")
    attempts = parallel(
        lambda i: send(path, issue if i == 0 else {**issue, "source_id": other["id"]}, f"issue-{i}")
    )
    assert sorted(a.status_code for a in attempts) == [201, 409], [a.text for a in attempts]
    draft = next(a.json() for a in attempts if a.status_code == 201)
    assert Decimal(draft["amount"]) == 700
    assert "INVENTORY_DRAFT" in report()["issues"]
    j = c.get("/journals/" + draft["journal_id"], headers=writer).json()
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
    final = report()
    assert not final["issues"]
    assert Decimal(final["layers"][0]["amount"]) == 500
    assert Decimal(final["layers"][0]["quantity"]) == 5
    assert Decimal(final["balances"][0]["closing"]) == 5
    assert Decimal(final["checks"][0]["gl"]) == 500
    # 같은 회사와 기간에서 회계팀 도구도 서비스가 계산한 원천을 그대로 반환한다.
    preview = c.get("/agent/queries/inventory", params=params, headers=writer)
    assert preview.status_code == 200, preview.text
    assert preview.json()["data"] == final
    later = c.get(
        "/inventory/valuation", params={"start": "2026-02-01", "end": "2026-02-28"}, headers=writer
    ).json()
    balance = later["balances"][0]
    assert Decimal(balance["opening"]) == Decimal(balance["closing"]) == 5
    assert Decimal(balance["opening_amount"]) == 500 and not later["rows"]
    url = "/inventory/valuation/download"
    assert (
        c.get(
            url,
            headers=writer,
            params={**params, "expected_digest": before["digest"], "format": "CSV"},
        ).status_code
        == 409
    )
    from hashlib import sha256
    from io import BytesIO

    from openpyxl import load_workbook
    from sqlalchemy import text

    # 조회 가능한 검토자라도 명세를 내려받을 권한까지 갖는 것은 아니다.
    download = {**params, "expected_digest": final["digest"], "format": "CSV"}
    assert c.get(url, headers=review, params=download).status_code == 403
    assert c.get(
        url, headers={**writer, "X-Company-ID": str(uuid4())}, params=download
    ).status_code in (403, 404)
    receipts = {}
    for fmt, magic in [("XLSX", b"PK"), ("PDF", b"%PDF"), ("CSV", b"SKU")]:
        file = c.get(
            url,
            headers=writer,
            params={**params, "expected_digest": final["digest"], "format": fmt},
        )
        assert file.status_code == 200 and magic in file.content
        receipts[fmt] = sha256(file.content).hexdigest()
        if fmt == "XLSX":
            cells = [
                str(cell)
                for sheet in load_workbook(BytesIO(file.content))
                for row in sheet.values
                for cell in row
            ]
            assert draft["journal_id"] in cells and "500.0000" in cells
        if fmt == "CSV":
            assert draft["journal_id"].encode() in file.content and b"500.0000" in file.content
    audits = connection.execute(
        text("SELECT format,file_hash FROM inventory_downloads WHERE fingerprint=:d"),
        {"d": final["digest"]},
    ).all()
    assert len(audits) == 3 and dict(audits) == receipts
    connection.commit()
    current_tax = tax_report()
    assert current_tax["source_digest"] != old_tax["source_digest"]
    tax_sheets = {sheet["title"]: sheet["rows"] for sheet in current_tax["sheets"]}
    assert Decimal(tax_sheets["재고 수불·평가"][0][-1]) == 500
    assert Decimal(dict(tax_sheets["장부 요약"])["장부 손익"]) == 1000
    assert any(row[8] == draft["journal_id"] for row in tax_sheets["재고 전표 근거"])
    assert Decimal(tax_sheets["재고 GL 대사"][0][-1]) == 0
    validation = c.get(
        "/agent/queries/tax-preparation", params={"period_id": tax_period["id"]}, headers=owner
    )
    assert validation.status_code == 200, validation.text
    assert "재고 수불·평가" in validation.json()["data"]["coverage"]
    stale = c.post(
        tax_path + "/events",
        headers={**owner, "Idempotency-Key": str(uuid4())},
        json={"expected_digest": old_tax["source_digest"], "format": "XLSX"},
    )
    assert stale.status_code == 409
    reviewed = c.post(
        tax_path + "/events",
        headers={**checker, "Idempotency-Key": str(uuid4())},
        json={"expected_digest": current_tax["source_digest"]},
    )
    assert reviewed.status_code == 201, reviewed.text
    tax_exports = []
    for fmt in ("XLSX", "CSV", "PDF"):
        package = tax_create(
            tax_path + "/events", expected_digest=current_tax["source_digest"], format=fmt
        )
        assert package["includes_inventory"]
        download_tax = f"/tax/preparation/packages/{package['id']}/download"
        tax_exports.append(download_tax)
        assert c.get(download_tax, headers=checker).status_code == 403
        data = c.get(download_tax, headers=owner)
        assert data.status_code == 200, data.text
        if fmt == "XLSX":
            assert (
                list(load_workbook(BytesIO(data.content))["재고 수불·평가"].values)[1][-1]
                == "500.0000"
            )
        elif fmt == "CSV":
            assert draft["journal_id"].encode() in data.content
        else:
            assert data.content.startswith(b"%PDF")
    assert c.get(tax_exports[0], headers={**owner, "X-Company-ID": str(uuid4())}).status_code in (
        403,
        404,
    )
    # 테스트 회사의 회계 담당자에게 세무 조회를 부여하고 재고 권한만 회수한다.
    connection.execute(
        text(
            "INSERT INTO role_permissions (role_code, permission_code) VALUES "
            "('ACCOUNTANT','tax.read')"
        )
    )
    connection.commit()
    assert c.get(tax_exports[0], headers=writer).status_code == 200
    # 장부 조회가 유지되더라도 재고 조회를 회수하면 과거 파일을 내려받을 수 없다.
    connection.execute(
        text(
            "DELETE FROM role_permissions "
            "WHERE role_code='ACCOUNTANT' AND permission_code='inventory.read'"
        )
    )
    connection.commit()
    assert c.get(tax_exports[0], headers=writer).status_code == 403
    limited = c.get(tax_path, headers=writer)
    assert limited.status_code == 200
    assert not any(s["title"].startswith("재고 ") for s in limited.json()["sheets"])
    close_period(c, owner, writer, review, period)
    assert send(path, receipt, "locked").json()["code"] == "PERIOD_NOT_OPEN"
