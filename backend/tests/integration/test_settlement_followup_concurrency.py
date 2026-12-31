"""별도 PostgreSQL 연결에서 미배분금 후속 배분 경합을 검증한다."""

from decimal import Decimal
from uuid import uuid4

from tests.integration.test_business_document_concurrency import (
    isolated_document_client as isolated_document_client,
)
from tests.integration.test_business_document_concurrency import parallel
from tests.integration.test_finance_allocations import confirm, make_source
from tests.integration.test_finance_flow import create_settlement, post_journal


def test_concurrent_followups_share_one_available_balance(isolated_document_client):
    c, (owner, writer, payload, accounts, cp, connection) = isolated_document_client
    from sqlalchemy import text

    kind = "AR"
    advance, cash, control = (accounts[key] for key in ("선수금", "보통예금", "매출채권"))
    targets = [make_source(c, owner, writer, payload, accounts, cp, kind, 100) for _ in range(2)]
    original = post_journal(
        c,
        owner,
        writer,
        payload,
        [
            {"account_id": cash, "debit_amount": "80"},
            {"account_id": advance, "counterparty_id": cp, "credit_amount": "80"},
        ],
    )
    path, header = create_settlement(c, writer, original, kind, 80)
    saved = confirm(c, writer, path, header)
    assert saved.status_code == 200, saved.text
    header = saved.json()
    journals = [
        post_journal(
            c,
            owner,
            writer,
            {**payload, "entry_date": "2026-01-03"},
            [
                {"account_id": advance, "counterparty_id": cp, "debit_amount": "60"},
                {"account_id": control, "counterparty_id": cp, "credit_amount": "60"},
            ],
        )
        for _ in range(2)
    ]

    def submit(index):
        target, transfer = targets[index], journals[index]
        return c.post(
            f"/{path}/{header['id']}/applications",
            headers={**writer, "Idempotency-Key": str(uuid4())},
            json={
                "expected_version": header["version"],
                "journal_id": transfer["id"],
                "journal_version": transfer["version"],
                "reason": "미배분 입금 적용",
                "allocations": [
                    {
                        "target_id": target["id"],
                        "expected_version": target["version"],
                        "allocated_amount": "60",
                    }
                ],
            },
        )

    responses = parallel(submit)
    assert sorted(item.status_code for item in responses) == [200, 409]
    assert next(r for r in responses if r.status_code == 409).json()["code"] == (
        "SETTLEMENT_ALLOCATION_EXCEEDED"
    )
    assert connection.scalar(text("SELECT count(*) FROM settlement_applications")) == 1
    assert connection.scalar(text("SELECT sum(amount) FROM settlement_application_lines")) == 60
    # 연결에 실패한 대체 전표가 남으면 마감 대사 차이가 드러난다.
    report = c.get("/receivables/reconciliation", headers=writer, params={"as_of": "2026-01-31"})
    assert report.json()["status"] == "MISMATCH"
    assert Decimal(report.json()["difference"]) == 60
