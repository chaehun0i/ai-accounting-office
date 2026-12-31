"""세무 사실의 거래 ID와 직접 연결된 보조부만 기간 말 기준으로 투영한다."""

from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.accounting.journals.infrastructure.models import JournalModel
from app.accounting.journals.infrastructure.repository import JournalRepository
from app.accounting.transactions.domain.entities import Transaction
from app.core.digests import digest
from app.finance.receivables.domain.entities import Obligation
from app.finance.receivables.infrastructure.repository import ObligationRepository
from app.finance.settlements.domain.entities import Settlement
from app.finance.settlements.infrastructure.repository import SettlementRepository
from app.tax.contracts import Check, PaymentProof, Preparation, Vat, Withholding

# 조회와 파일 다운로드에 동일한 권한을 적용한다. 검토자에게는 세무 확인 코드만 제공한다.
DETAIL_PERMISSIONS = frozenset({"receivable.read", "payable.read", "journal.read", "evidence.read"})


def _proof(
    session: Session,
    company: UUID,
    kind: Literal["AR", "AP"],
    fact: Vat | Withholding,
    transaction: Transaction,
    target: Obligation | None,
    header: Settlement | None,
    amount: Decimal | None,
    cutoff: date,
) -> PaymentProof:
    issues: list[str] = []
    journals = JournalRepository(session)
    origin = (
        journals.get(company, target.origin_journal_id)
        if target and target.origin_journal_id
        else None
    )
    payment = journals.get(company, header.journal_entry_id) if header else None
    reversals = []
    for journal in (origin, payment):
        if journal:
            reverse = journals.reversal(company, journal.id)
            if reverse and reverse.entry_date <= cutoff:
                reversals.append(reverse.id)
    reversal = journals.reversal(company, payment.id) if payment else None
    cancelled = (
        header is not None
        and header.status != "DRAFT"
        and reversal is not None
        and reversal.status == "POSTED"
        and header.settlement_date <= reversal.entry_date <= cutoff
    )
    if reversals:
        issues.append("PAYMENT_REVERSAL")
    origin_version = None
    if target:
        if not origin or origin.status != "POSTED" or origin.entry_date > cutoff:
            issues.append("PAYMENT_PENDING")
        if target.status == "PARTIAL":
            issues.append("PAYMENT_PARTIAL")
        if target.status == "OPEN":
            issues.append("PAYMENT_OPEN")
        if transaction.counterparty_id and transaction.counterparty_id != target.counterparty_id:
            issues.append("PAYMENT_SOURCE_MISMATCH")
        if (
            isinstance(fact, Vat)
            and fact.evidence_id
            and fact.evidence_id not in target.evidence_ids
        ):
            issues.append("PAYMENT_SOURCE_MISMATCH")
        repo = ObligationRepository(session, kind)
        origin_version = max(
            1, target.version - repo.correction_count_after(company, target.id, cutoff)
        )
        if repo.adjusted(company, target.id, cutoff):
            issues.append("PAYMENT_ADJUSTMENT")
    applied = tuple(
        (item.journal_id, item.effective_date, line.allocated_amount)
        for item in (header.applications if header else ())
        if item.effective_date <= cutoff
        for line in item.lines
        if target is None or line.target_id == target.id
    )
    all_applied = sum(
        (
            line.allocated_amount
            for item in (header.applications if header else ())
            if item.effective_date <= cutoff
            for line in item.lines
        ),
        Decimal(0),
    )
    if applied:
        issues.append("PAYMENT_FOLLOWUP")
    if header:
        if header.status == "DRAFT":
            issues.append("PAYMENT_DRAFT")
        elif not cancelled and header.unapplied_amount > all_applied:
            issues.append("PAYMENT_UNAPPLIED")
        if (
            not payment
            or payment.status != "POSTED"
            or payment.entry_date != header.settlement_date
        ):
            issues.append("PAYMENT_SOURCE_MISMATCH")
        if not payment or not payment.evidence_ids:
            issues.append("PAYMENT_EVIDENCE_MISSING")
        if isinstance(fact, Withholding) and (
            transaction.amount != header.total_amount
            or (fact.evidence_id and payment and fact.evidence_id not in payment.evidence_ids)
        ):
            issues.append("PAYMENT_SOURCE_MISMATCH")
    return PaymentProof(
        fact_id=fact.id,
        kind=kind,
        origin_id=target.id if target else None,
        transaction_id=target.source_transaction_id if target else None,
        counterparty_id=target.counterparty_id if target else None,
        origin_date=target.origin_date if target else None,
        origin_amount=target.original_amount if target else None,
        origin_journal_id=target.origin_journal_id if target else None,
        origin_version=origin_version,
        outstanding=target.outstanding_amount if target else None,
        settlement_id=header.id if header else None,
        settlement_version=header.version if header else None,
        settlement_date=header.settlement_date if header else None,
        payment_journal_id=header.journal_entry_id if header else None,
        payment_transaction_id=payment.source_transaction_id if payment else None,
        payment_amount=header.total_amount if header else None,
        allocated=(
            Decimal(0)
            if cancelled
            else (amount or Decimal(0)) + sum((r[2] for r in applied), Decimal(0))
            if header and header.status != "DRAFT" and (amount is not None or applied)
            else None
        ),
        unapplied=(
            Decimal(0)
            if cancelled
            else header.unapplied_amount - all_applied
            if header and header.status != "DRAFT"
            else None
        ),
        status="REVERSED" if cancelled else header.status if header else "OPEN",
        evidence_ids=tuple(sorted(payment.evidence_ids)) if payment else (),
        origin_evidence_ids=tuple(sorted(target.evidence_ids)) if target else (),
        reversal_ids=tuple(reversals),
        reversal_date=reversal.entry_date if reversal and cancelled else None,
        applications=applied,
        issues=tuple(dict.fromkeys(issues)),
    )


def linked_payments(
    session: Session, company: UUID, cutoff: date, fact: Vat | Withholding, tx: Transaction
) -> list[PaymentProof]:
    kind: Literal["AR", "AP"] = (
        "AR" if isinstance(fact, Vat) and fact.direction == "INFLOW" else "AP"
    )
    targets = ObligationRepository(session, kind)
    settlements = SettlementRepository(session, kind)
    proofs: list[PaymentProof] = []
    if isinstance(fact, Vat):
        # 원거래를 직접 참조하는 청구서 또는 원거래의 기표 전표만 허용한다.
        model = targets.model
        journals = select(JournalModel.id).where(
            JournalModel.company_id == company,
            JournalModel.source_transaction_id == tx.id,
            JournalModel.status == "POSTED",
            JournalModel.entry_date <= cutoff,
        )
        ids = session.scalars(
            select(model.id)
            .where(
                model.company_id == company,
                (model.source_transaction_id == tx.id) | model.origin_journal_id.in_(journals),
            )
            .order_by(model.id)
        )
        for target_id in ids:
            target = targets.get(company, target_id, cutoff)
            if not target or target.origin_date > cutoff:
                continue
            matched = [
                h
                for h in settlements.list(company, target_id)
                if h.settlement_date <= cutoff
                and (
                    any(line.target_id == target_id for line in h.allocations)
                    or any(
                        app.effective_date <= cutoff
                        and any(line.target_id == target_id for line in app.lines)
                        for app in h.applications
                    )
                )
            ]
            if not matched:
                proofs.append(_proof(session, company, kind, fact, tx, target, None, None, cutoff))
            for header in matched:
                line = next((a for a in header.allocations if a.target_id == target_id), None)
                proofs.append(
                    _proof(
                        session,
                        company,
                        kind,
                        fact,
                        tx,
                        target,
                        header,
                        line.allocated_amount if line else None,
                        cutoff,
                    )
                )
        # 여러 번 부분 정산한 동일 원금은 한 번만 비교한다.
        amounts = {p.origin_id: p.origin_amount for p in proofs}
        if proofs and sum((v for v in amounts.values() if v is not None), Decimal(0)) != tx.amount:
            for proof in proofs:
                if "PAYMENT_SOURCE_MISMATCH" not in proof.issues:
                    proof.issues += ("PAYMENT_SOURCE_MISMATCH",)
    else:
        # 지급일을 세무 귀속일로 추정하지 않고 지급 거래를 직접 참조한 전표를 찾는다.
        journal_ids = session.scalars(
            select(JournalModel.id).where(
                JournalModel.company_id == company,
                JournalModel.source_transaction_id == tx.id,
                JournalModel.status == "POSTED",
                JournalModel.entry_date <= cutoff,
            )
        )
        # 여러 전표가 연결된 경우 임의의 한 건을 지급 근거로 고르지 않는다.
        matches = [key for jid in journal_ids if (key := settlements.origin(company, jid))]
        if len(matches) != 1:
            return []
        resource = matches[0]
        record = settlements.get(company, resource) if resource else None
        if record and record.settlement_date <= cutoff:
            original = {line.target_id: line.allocated_amount for line in record.allocations}
            applied_targets = {
                line.target_id
                for app in record.applications
                if app.effective_date <= cutoff
                for line in app.lines
            }
            if not original and not applied_targets:
                proofs.append(_proof(session, company, kind, fact, tx, None, record, None, cutoff))
            for target_id in sorted(set(original) | applied_targets):
                target = targets.get(company, target_id, cutoff)
                proofs.append(
                    _proof(
                        session,
                        company,
                        kind,
                        fact,
                        tx,
                        target,
                        record,
                        original.get(target_id),
                        cutoff,
                    )
                )
    return proofs


def connect_payments(
    session: Session, company: UUID, result: Preparation, transactions: tuple[Transaction, ...]
) -> None:
    by_id = {tx.id: tx for tx in transactions}
    proofs: list[PaymentProof] = []
    checks: list[Check] = []
    facts: tuple[Vat | Withholding, ...] = (
        result.vat_items if result.period.tax_type == "VAT" else result.withholding_items
    )
    for fact in facts:
        tx = by_id.get(fact.transaction_id)
        linked = linked_payments(session, company, result.period.period_end, fact, tx) if tx else []
        codes = (
            sorted({c for p in linked for c in p.issues}) if linked else ["PAYMENT_LINK_UNKNOWN"]
        )
        checks.extend(Check(code=c, severity="WARN", source_id=fact.id) for c in codes)
        proofs.extend(linked)
    result.checks += tuple(checks)
    result.payment_proofs = tuple(proofs)
    if proofs:
        result.source_digest = digest(
            {
                "tax": result.source_digest,
                "payments": [p.model_dump(mode="json", exclude_defaults=True) for p in proofs],
            }
        )
