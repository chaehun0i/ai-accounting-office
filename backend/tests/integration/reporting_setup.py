"""Common POSTED journal and independently CLOSED period for reporting tests."""

from tests.integration.closing_steps import close_period, reviewer
from tests.integration.test_finance_flow import post_journal
from tests.integration.test_journal_flow import prepare


def closed_company(client, auth_service, *, custom_account=False):
    owner, writer, payload, connection = prepare(client, auth_service)
    review = reviewer(client, owner, connection)
    accounts = {
        row["account_name"]: row["id"] for row in client.get("/accounts", headers=writer).json()
    }
    cash_account = accounts["현금및현금성자산"]
    if custom_account:
        created = client.post(
            "/accounts",
            headers=writer,
            json={
                "account_code": "TEST_CUSTOM_ASSET",
                "account_name": "신규 관리 자산",
                "account_type": "ASSET",
            },
        )
        assert created.status_code == 201, created.text
        cash_account = created.json()["id"]
    journal = post_journal(
        client,
        owner,
        writer,
        {
            "accounting_period_id": payload["accounting_period_id"],
            "entry_date": payload["entry_date"],
            "source_type": "MANUAL",
        },
        [
            {"account_id": cash_account, "debit_amount": "100.0000"},
            {"account_id": accounts["매출"], "credit_amount": "100.0000"},
        ],
    )
    run_id = close_period(client, owner, writer, review, payload["accounting_period_id"])
    return owner, writer, payload["accounting_period_id"], run_id, journal, connection
