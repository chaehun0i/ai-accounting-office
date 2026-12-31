"""다중 배분·미배분·실패 원자성을 실제 PostgreSQL에서 검증합니다."""

from decimal import Decimal
from uuid import uuid4

import pytest

from tests.integration.test_finance_flow import (
    allocate,
    create_settlement,
    finance_setup,
    post_journal,
    recognize,
)


def make_source(client, owner, writer, payload, accounts, cp, kind, amount):
    control = accounts["매출채권" if kind == "AR" else "매입채무"]
    other = accounts["매출" if kind == "AR" else "소모품비"]
    journal = post_journal(
        client,
        owner,
        writer,
        payload,
        [
            {
                "account_id": control,
                "counterparty_id": cp,
                "debit_amount" if kind == "AR" else "credit_amount": str(amount),
            },
            {"account_id": other, "credit_amount" if kind == "AR" else "debit_amount": str(amount)},
        ],
    )
    return recognize(client, writer, journal, kind)


def make_record(client, owner, writer, payload, accounts, cp, kind, amount, applied=None):
    control = accounts["매출채권" if kind == "AR" else "매입채무"]
    applied = amount if applied is None else applied
    lines = [
        {
            "account_id": accounts["보통예금"],
            "debit_amount" if kind == "AR" else "credit_amount": str(amount),
        }
    ]
    if applied:
        lines.append(
            {
                "account_id": control,
                "counterparty_id": cp,
                "credit_amount" if kind == "AR" else "debit_amount": str(applied),
            }
        )
    if amount > applied:
        lines.append(
            {
                "account_id": accounts["선수금" if kind == "AR" else "선급금"],
                "credit_amount" if kind == "AR" else "debit_amount": str(amount - applied),
            }
        )
    journal = post_journal(client, owner, writer, payload, lines)
    return create_settlement(client, writer, journal, kind, amount)


def confirm(client, writer, path, record, key=None):
    return client.post(
        f"/{path}/{record['id']}/confirm",
        headers={**writer, "Idempotency-Key": key or str(uuid4())},
        json={"expected_version": record["version"]},
    )


@pytest.mark.parametrize("kind", ["AR", "AP"])
def test_batch_and_unapplied(api_client, auth_service, kind):
    owner, writer, payload, accounts, cp, _ = finance_setup(api_client, auth_service)

    def source(amount):
        return make_source(api_client, owner, writer, payload, accounts, cp, kind, amount)

    def record(amount, applied=None):
        return make_record(api_client, owner, writer, payload, accounts, cp, kind, amount, applied)

    first, second = source(4000000), source(2000000)
    path, value = record(6000000)
    value = allocate(api_client, writer, path, value, [(first, 4000000), (second, 2000000)])
    result = confirm(api_client, writer, path, value)
    assert result.status_code == 200, result.text
    assert Decimal(result.json()["unapplied_amount"]) == 0
    targets = "receivables" if kind == "AR" else "payables"
    for target in (first, second):
        assert (
            api_client.get(f"/{targets}/{target['id']}?as_of=2026-01-31", headers=writer).json()[
                "status"
            ]
            == "SETTLED"
        )
    third = source(4000000)
    path, value = record(6000000, 4000000)
    value = allocate(api_client, writer, path, value, [(third, 4000000)])
    result = confirm(api_client, writer, path, value)
    assert result.status_code == 200, result.text
    assert result.json()["status"] == "UNAPPLIED"
    assert Decimal(result.json()["unapplied_amount"]) == 2000000
    assert confirm(api_client, writer, path, value).status_code == 409


@pytest.mark.parametrize("kind", ["AR", "AP"])
def test_many_records_one_target_and_stale(api_client, auth_service, kind):
    owner, writer, payload, accounts, cp, _ = finance_setup(api_client, auth_service)
    target = make_source(api_client, owner, writer, payload, accounts, cp, kind, 100)
    path, first = make_record(api_client, owner, writer, payload, accounts, cp, kind, 60)
    path, second = make_record(api_client, owner, writer, payload, accounts, cp, kind, 40)
    first = allocate(api_client, writer, path, first, [(target, 60)])
    second = allocate(api_client, writer, path, second, [(target, 40)])
    assert confirm(api_client, writer, path, first).status_code == 200
    response = confirm(api_client, writer, path, second)
    assert response.status_code == 409
    assert response.json()["code"] == "SETTLEMENT_TARGET_STALE"
    targets = "receivables" if kind == "AR" else "payables"
    target = api_client.get(f"/{targets}/{target['id']}?as_of=2026-01-31", headers=writer).json()
    second = allocate(api_client, writer, path, second, [(target, 40)])
    assert confirm(api_client, writer, path, second).status_code == 200
    assert (
        api_client.get(f"/{targets}/{target['id']}?as_of=2026-01-31", headers=writer).json()[
            "status"
        ]
        == "SETTLED"
    )


@pytest.mark.parametrize("kind", ["AR", "AP"])
def test_overallocation_and_rollback(api_client, auth_service, kind, monkeypatch):
    from app.finance.settlements.infrastructure.repository import SettlementRepository

    owner, writer, payload, accounts, cp, _ = finance_setup(api_client, auth_service)
    target = make_source(api_client, owner, writer, payload, accounts, cp, kind, 100)
    path, value = make_record(api_client, owner, writer, payload, accounts, cp, kind, 100)
    url = f"/{path}/{value['id']}/allocations"

    def request(amount, target_id=target["id"]):
        return api_client.post(
            url,
            headers={**writer, "Idempotency-Key": str(uuid4())},
            json={
                "expected_version": value["version"],
                "allocations": [
                    {
                        "target_id": target_id,
                        "expected_version": target["version"],
                        "allocated_amount": str(amount),
                    }
                ],
            },
        )

    assert request(101).status_code == 422
    assert request(1, str(uuid4())).status_code == 404
    value = allocate(api_client, writer, path, value, [(target, 100)])
    original = SettlementRepository.confirm

    def failure(self, record):
        original(self, record)
        raise RuntimeError("테스트 실패 주입")

    monkeypatch.setattr(SettlementRepository, "confirm", failure)
    failed = confirm(api_client, writer, path, value)
    assert failed.status_code == 500
    assert failed.json()["code"] == "INTERNAL_ERROR"
    assert "테스트 실패 주입" not in failed.text
    assert api_client.get(f"/{path}/{value['id']}", headers=writer).json()["status"] == "DRAFT"
    targets = "receivables" if kind == "AR" else "payables"
    unchanged = api_client.get(f"/{targets}/{target['id']}?as_of=2026-01-31", headers=writer).json()
    assert unchanged["version"] == target["version"]
    assert Decimal(unchanged["outstanding_amount"]) == 100


@pytest.mark.parametrize("kind", ["AR", "AP"])
def test_review_draft_period_and_reversal(api_client, auth_service, kind):
    from sqlalchemy import text

    from tests.integration.test_journal_flow import command

    owner, writer, payload, accounts, cp, connection = finance_setup(api_client, auth_service)
    target = make_source(api_client, owner, writer, payload, accounts, cp, kind, 100)
    path, record = make_record(api_client, owner, writer, payload, accounts, cp, kind, 80, 60)
    draft = allocate(api_client, writer, path, record, [(target, 50)])
    failed = confirm(api_client, writer, path, draft)
    assert failed.json()["code"] == "SETTLEMENT_JOURNAL_MISMATCH"
    fixed = allocate(api_client, writer, path, draft, [(target, 60)])

    # 정정한 초안도 확정 시점의 기간 잠금과 역분개 상태를 다시 확인한다.
    def set_status(status):
        connection.execute(
            text("UPDATE accounting_periods SET status=:s WHERE id=:id"),
            {"s": status, "id": payload["accounting_period_id"]},
        )

    set_status("CLOSING")
    assert confirm(api_client, writer, path, fixed).json()["code"] == "PERIOD_NOT_OPEN"
    set_status("OPEN")
    url = "/journals/" + record["journal_entry_id"]
    journal = api_client.get(url, headers=writer).json()
    reversal = command(api_client, owner, journal, "reverse", reversal_date="2026-01-03")
    assert reversal.status_code == 200, reversal.text
    assert confirm(api_client, writer, path, fixed).json()["code"] == "SETTLEMENT_REVERSAL_REVIEW"
    current = api_client.get(f"/{path}/{record['id']}", headers=writer).json()
    assert current["status"] == "DRAFT"
    assert current["reversal_id"] == reversal.json()["id"]
    assert current["reversal_status"] == "DRAFT"
    assert api_client.get(url, headers=writer).json() == journal


@pytest.mark.parametrize("kind", ["AR", "AP"])
def test_posted_reversal_preserves_prior_balances(api_client, auth_service, kind):
    from tests.integration.test_journal_flow import command

    owner, writer, payload, accounts, cp, _ = finance_setup(api_client, auth_service)
    target = make_source(api_client, owner, writer, payload, accounts, cp, kind, 100)
    path, original = make_record(api_client, owner, writer, payload, accounts, cp, kind, 80, 60)
    original = allocate(api_client, writer, path, original, [(target, 60)])
    saved = confirm(api_client, writer, path, original)
    assert saved.status_code == 200
    original = saved.json()
    journal_path = f"/journals/{original['journal_entry_id']}"
    journal = api_client.get(journal_path, headers=writer).json()
    targets = "receivables" if kind == "AR" else "payables"

    def balances(day, amount, status):
        args = {"headers": writer, "params": {"as_of": day}}
        item = api_client.get(f"/{targets}/{target['id']}", **args).json()
        assert Decimal(item["outstanding_amount"]) == amount
        assert item["status"] == status
        aging = api_client.get(f"/{targets}/aging", **args).json()
        assert Decimal(aging["total_outstanding"]) == amount
        report = api_client.get(f"/{targets}/reconciliation", **args).json()
        assert report["status"] == "MATCHED"
        assert Decimal(report["gl_amount"]) == amount

    balances("2026-01-02", 40, "PARTIAL")

    def request_reverse(actor, day, key=None, version=original["version"]):
        return api_client.post(
            f"/{path}/{original['id']}/reverse",
            headers={**actor, "Idempotency-Key": key or str(uuid4())},
            json={"expected_version": version, "reason": "확정 정산 취소", "reversal_date": day},
        )

    assert request_reverse(writer, "2026-01-03").status_code == 403
    assert request_reverse(owner, "2026-01-03", version=original["version"] + 1).status_code == 409
    early = request_reverse(owner, "2026-01-01")
    assert early.json()["code"] == "SETTLEMENT_REVERSAL_DATE"
    key = str(uuid4())
    created = request_reverse(owner, "2026-01-03", key)
    assert created.status_code == 200, created.text
    reverse = created.json()
    assert request_reverse(owner, "2026-01-03", key).json() == reverse
    duplicate = command(api_client, owner, journal, "reverse", reversal_date="2026-01-04")
    assert duplicate.status_code == 409
    balances("2026-01-03", 40, "PARTIAL")
    for action in ("submit", "request-review"):
        reply = command(api_client, owner, reverse, action)
        assert reply.status_code == 200, reply.text
        reverse = reply.json()
    assert command(api_client, owner, reverse, "approve").status_code == 403
    from tests.integration.closing_steps import reviewer

    checker = reviewer(api_client, owner, _)
    approved = command(api_client, checker, reverse, "approve")
    assert approved.status_code == 200, approved.text
    posted = command(api_client, owner, approved.json(), "post")
    assert posted.status_code == 200, posted.text
    balances("2026-01-02", 40, "PARTIAL")
    balances("2026-01-03", 100, "OPEN")
    header = api_client.get(f"/{path}/{original['id']}", headers=writer).json()
    assert header["allocations"] == original["allocations"]
    assert header["version"] == original["version"]
    assert header["reversal_date"] == "2026-01-03"
    assert header["reversal_status"] == "POSTED"
    assert api_client.get(journal_path, headers=writer).json() == journal
    second = command(api_client, owner, posted.json(), "reverse", reversal_date="2026-01-04")
    assert second.json()["code"] == "SETTLEMENT_CORRECTION_REQUIRED"


@pytest.mark.parametrize("kind", ["AR", "AP"])
def test_followup_applies_only_approved_advance_transfer(api_client, auth_service, kind):
    from tests.integration.test_journal_flow import command

    c = api_client
    owner, writer, payload, accounts, cp, _ = finance_setup(c, auth_service)
    targets = "receivables" if kind == "AR" else "payables"
    control = accounts["매출채권" if kind == "AR" else "매입채무"]
    advance = accounts["선수금" if kind == "AR" else "선급금"]
    cash = accounts["보통예금"]
    incoming, outgoing = (
        ("debit_amount", "credit_amount") if kind == "AR" else ("credit_amount", "debit_amount")
    )
    first = make_source(c, owner, writer, payload, accounts, cp, kind, 100)
    second = make_source(c, owner, writer, payload, accounts, cp, kind, 100)
    original = post_journal(
        c,
        owner,
        writer,
        payload,
        [
            {"account_id": cash, incoming: "80"},
            {"account_id": advance, outgoing: "80", "counterparty_id": cp},
        ],
    )
    path, header = create_settlement(c, writer, original, kind, 80)
    saved = confirm(c, writer, path, header)
    assert saved.status_code == 200, saved.text
    header = saved.json()
    day = "2026-01-03"

    def transfer(account):
        return post_journal(
            c,
            owner,
            writer,
            {**payload, "entry_date": day},
            [
                {"account_id": account, incoming: "70", "counterparty_id": cp},
                {"account_id": control, outgoing: "70", "counterparty_id": cp},
            ],
        )

    bad = transfer(cash)
    journal = transfer(advance)
    url = f"/{path}/{header['id']}/applications"
    data = dict(
        expected_version=header["version"],
        journal_id=journal["id"],
        journal_version=journal["version"],
        reason="선수금·선급금 적용",
        allocations=[
            dict(target_id=first["id"], expected_version=first["version"], allocated_amount="40"),
            dict(target_id=second["id"], expected_version=second["version"], allocated_amount="30"),
        ],
    )

    def apply(body, key=None, actor=writer):
        return c.post(url, headers={**actor, "Idempotency-Key": key or str(uuid4())}, json=body)

    assert (
        apply({**data, "journal_id": bad["id"], "journal_version": bad["version"]}).status_code
        == 409
    )
    assert apply(data, actor={**writer, "X-Company-ID": str(uuid4())}).status_code in (403, 404)
    assert not c.get(f"/{path}/{header['id']}", headers=writer).json()["applications"]
    key = str(uuid4())
    ok = apply(data, key)
    assert ok.status_code == 200, ok.text
    assert apply(data, key).json() == ok.json()
    assert apply(data).json()["code"] == "SETTLEMENT_APPLICATION_EXISTS"
    assert ok.json()["allocations"] == []
    assert Decimal(ok.json()["unapplied_amount"]) == 80
    assert ok.json()["applications"][0]["journal_id"] == journal["id"]
    for target, expected in ((first, 60), (second, 70)):
        for date, balance in (("2026-01-02", 100), (day, expected)):
            row = c.get(f"/{targets}/{target['id']}", headers=writer, params={"as_of": date}).json()
            assert Decimal(row["outstanding_amount"]) == balance
    # 잘못된 대체 전표만 별도로 취소하여 후속 배분의 GL 대사를 확인한다.
    reversal = command(c, owner, bad, "reverse", reversal_date=day).json()
    from tests.integration.closing_steps import reviewer

    checker = reviewer(c, owner, _)
    for actor, action in (
        (owner, "submit"),
        (owner, "request-review"),
        (checker, "approve"),
        (owner, "post"),
    ):
        reply = command(c, actor, reversal, action)
        assert reply.status_code == 200, reply.text
        reversal = reply.json()
    report = c.get(f"/{targets}/reconciliation", headers=writer, params={"as_of": day}).json()
    assert report["status"] == "MATCHED"
    assert Decimal(report["gl_amount"]) == 130
    for origin in (original, journal):
        blocked = command(c, owner, origin, "reverse", reversal_date=day)
        assert blocked.json()["code"] == "SETTLEMENT_APPLICATION_DEPENDENCY"
