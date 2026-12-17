import calendar

# 기표한 취득 원천을 검증하고 누계 목표와 이미 기표한 금액의 차이만 제안한다.
from collections.abc import Callable
from dataclasses import asdict
from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from app.accounting.journals.application.service import validate_journal
from app.accounting.journals.domain.entities import Journal, JournalLine
from app.accounting.journals.domain.errors import AccountingError
from app.accounting.periods.domain.entities import Period
from app.assets.application.contracts import Assets, AssetUnitOfWork
from app.assets.domain.entities import AssetPolicy, DepreciationLine, DepreciationRun, FixedAsset
from app.assets.domain.rules import cumulative_depreciation, money, validate_asset
from app.companies.application.service import require_company
from app.contracts.access_errors import ResourceNotFound, StateConflict, VersionConflict
from app.core.digests import value_digest
from app.identity.users.domain.entities import Principal
from app.reporting.center.render import ReportDocument, render


def register_digest(assets: list[FixedAsset], policies: list[AssetPolicy]) -> str:
    # 표시용 문자열이나 임의 실행 시각이 아닌 저장된 원천 필드를 정규화한다.
    return value_digest(([asdict(a) for a in assets], [asdict(p) for p in policies]))


def reconciliation(store: Assets, company: UUID, period: Period) -> dict[str, object]:
    # 취득 전표와 누계액 계정은 자산 전용으로 지정한다. 다른 분개가 섞이면 차이를 그대로 노출한다.
    all_assets = store.list(company)
    policies = store.policies(company)
    assets = [a for a in all_assets if a.acquisition_date <= period.end_date]
    run = store.run(company, period.id)
    posted = store.posted(company, period.end_date) if assets else {}
    actual = store.balances(company, period.end_date) if assets else {}
    expected: dict[UUID, Decimal] = {}
    issues: set[str] = set()
    rows = []
    lines = {line.fixed_asset_id: line for line in run.lines} if run else {}
    for asset in assets:
        acc = posted.get(asset.id, Decimal(0))
        expected[asset.asset_account_id] = (
            expected.get(asset.asset_account_id, Decimal(0)) + asset.acquisition_cost
        )
        expected[asset.accumulated_account_id] = (
            expected.get(asset.accumulated_account_id, Decimal(0)) - acc
        )
        if store.is_reversed(company, asset.acquisition_journal_id, period.end_date):
            issues.add("ASSET_SOURCE_REVERSED")
        if asset.in_service_date <= period.end_date:
            line = lines.get(asset.id)
            if not line:
                issues.add("DEPRECIATION_MISSING")
            elif line.closing_accumulated != acc:
                issues.add("DEPRECIATION_PENDING")
        rows.append(
            {
                "id": asset.id,
                "code": asset.asset_code,
                "name": asset.asset_name,
                "acquisition": asset.acquisition_journal_id,
                "cost": str(asset.acquisition_cost),
                "acquired_on": asset.acquisition_date.isoformat(),
                "in_service": asset.in_service_date.isoformat(),
                "life": str(asset.useful_life_months),
                "residual": str(asset.residual_value),
                "posted": str(acc),
                "carrying": str(asset.acquisition_cost - acc),
            }
        )
    differences = []
    for account, balance in expected.items():
        gl = actual.get(account, Decimal(0))
        if gl != balance:
            issues.add("ASSET_GL_MISMATCH")
            differences.append(
                {
                    "account": account,
                    "expected": str(balance),
                    "actual": str(gl),
                    "difference": str(gl - balance),
                }
            )
    return {
        "period_version": period.version,
        "report_digest": value_digest(
            (
                company,
                period.id,
                period.close_version,
                rows,
                asdict(run) if run else None,
                differences,
                sorted(issues),
            )
        ),
        "status": period.status,
        "digest": register_digest(all_assets, policies),
        "rows": rows,
        "run": run,
        "differences": differences,
        "issues": sorted(issues),
    }


class AssetService:
    def report(self, actor: Principal, company: UUID, period_id: UUID) -> dict[str, object]:
        with self.factory() as uow:
            require_company(uow, actor, company, "asset.read")
            require_company(uow, actor, company, "ledger.read")
            uow.lock_period(company, period_id)
            period = uow.periods.get(company_id=company, resource_id=period_id)
            if not period:
                raise ResourceNotFound()
            uow.dimensions.lock_scope(company)
            return reconciliation(uow.assets, company, period)

    def download(
        self, actor: Principal, company: UUID, period_id: UUID, expected_digest: str, format: str
    ) -> tuple[bytes, str, str]:
        # 명세는 세무 검토용 부속자료다. 회계상 상각비로 손금 인정액을 판단하지 않는다.
        with self.factory() as uow:
            for permission in ("asset.read", "ledger.read", "report.export"):
                require_company(uow, actor, company, permission)
            uow.lock_period(company, period_id)
            period = uow.periods.get(company_id=company, resource_id=period_id)
            if not period:
                raise ResourceNotFound()
            uow.dimensions.lock_scope(company)
            result = reconciliation(uow.assets, company, period)
            if result["report_digest"] != expected_digest:
                raise VersionConflict()
            if period.status != "CLOSED" or result["issues"] or not result["rows"]:
                raise StateConflict()
            run = uow.assets.run(company, period_id)
            items = {line.fixed_asset_id: line for line in run.lines} if run else {}
            details: list[tuple[str, ...]] = []
            for asset in uow.assets.list(company):
                if asset.acquisition_date > period.end_date:
                    continue
                line = items.get(asset.id)
                entry = uow.journals.get(company, asset.acquisition_journal_id)
                if not entry:
                    raise StateConflict()
                # 코드와 이름을 한 셀에 묶어 수식 문자가 첫 글자가 되지 않게 한다.
                details.extend(
                    [
                        ("자산", asset.asset_code + " · " + asset.asset_name, str(asset.id)),
                        ("취득", str(asset.acquisition_date), str(entry.id)),
                        ("원가 / 잔존가치", str(asset.acquisition_cost), str(asset.residual_value)),
                        (
                            "사용 개시 / 내용연수(개월)",
                            str(asset.in_service_date),
                            str(asset.useful_life_months),
                        ),
                        (
                            "기초 누계 / 당월 상각",
                            str(line.opening_accumulated if line else 0),
                            str(line.current_depreciation if line else 0),
                        ),
                        (
                            "기말 누계 / 장부가액",
                            str(line.closing_accumulated if line else 0),
                            str(line.carrying_amount if line else asset.acquisition_cost),
                        ),
                        (
                            "상각 전표",
                            str(line.proposed_journal_id)
                            if line and line.proposed_journal_id
                            else "해당 없음",
                            "",
                        ),
                    ]
                )
                details.extend(("취득 증빙", str(e), "") for e in entry.evidence_ids)
            doc = ReportDocument(
                metadata=(
                    ("용도", "고정자산 회계 검토자료 · 세무상 인정액 미판정"),
                    ("회사", str(company)),
                    ("월말", str(period.end_date)),
                    ("마감 버전", str(period.close_version)),
                    ("원천 해시", expected_digest),
                    ("상각 실행", str(run.id) if run else "해당 없음"),
                    ("정책 버전", str(run.policy_version) if run else "해당 없음"),
                ),
                columns=("항목", "원천 / 값", "참조 / 값"),
                rows=tuple(details),
            )
        return render(doc, format)

    def __init__(self, factory: Callable[[], AssetUnitOfWork]) -> None:
        self.factory = factory

    def policies(self, actor: Principal, company: UUID) -> list[AssetPolicy]:
        with self.factory() as uow:
            require_company(uow, actor, company, "asset.read")
            return uow.assets.policies(company)

    def create_policy(
        self,
        actor: Principal,
        company: UUID,
        *,
        key: str,
        effective_from: date,
        proration: str,
        acquisition_month: str,
    ) -> AssetPolicy:
        if (
            effective_from.day != 1
            or proration not in ("MONTHLY", "DAILY")
            or acquisition_month not in ("FULL", "NEXT_MONTH")
        ):
            raise AccountingError(
                "ASSET_POLICY_INVALID", "월초부터 적용할 상각정책을 확인해 주세요."
            )
        with self.factory() as uow:
            require_company(uow, actor, company, "asset.manage")
            uow.dimensions.lock_scope(company)
            old_id = uow.assets.replay(
                company,
                actor.user_id,
                "policy",
                key,
                value_digest((effective_from, proration, acquisition_month)),
            )
            policies = uow.assets.policies(company)
            if old_id:
                return next(p for p in policies if p.id == old_id)
            latest = uow.assets.latest_run_date(company)
            if (policies and effective_from <= policies[-1].effective_from) or (
                latest and effective_from <= latest
            ):
                raise StateConflict()
            value = AssetPolicy(
                id=uuid4(),
                company_id=company,
                version=len(policies) + 1,
                effective_from=effective_from,
                proration=proration,
                acquisition_month=acquisition_month,
                created_by=actor.user_id,
                created_at=uow.now(),
            )
            uow.assets.add_policy(value)
            return value

    def list_assets(self, actor: Principal, company: UUID) -> list[FixedAsset]:
        with self.factory() as uow:
            require_company(uow, actor, company, "asset.read")
            return uow.assets.list(company)

    def register(
        self, actor: Principal, value: FixedAsset, key: str, expected_version: int
    ) -> FixedAsset:
        validate_asset(value)
        with self.factory() as uow:
            require_company(uow, actor, value.company_id, "asset.manage")
            require_company(uow, actor, value.company_id, "journal.read")
            # 기표 경로와 동일하게 기간, 계정, 회사 순서로 잠근다.
            acquisition = uow.journals.get(value.company_id, value.acquisition_journal_id)
            if acquisition is None:
                raise ResourceNotFound()
            uow.lock_period(value.company_id, acquisition.accounting_period_id)
            uow.lock_accounts(
                value.company_id,
                (value.asset_account_id, value.accumulated_account_id, value.expense_account_id),
            )
            uow.dimensions.lock_scope(value.company_id)
            company = value.company_id
            facts = {k: v for k, v in asdict(value).items() if k not in ("created_at", "id")}
            old_id = uow.assets.replay(
                company, actor.user_id, "asset", key, value_digest((facts, expected_version))
            )
            if old_id:
                return next(a for a in uow.assets.list(company) if a.id == old_id)
            if acquisition.version != expected_version:
                raise VersionConflict()
            period = uow.periods.get(
                company_id=company, resource_id=acquisition.accounting_period_id
            )
            if not period or period.status != "OPEN":
                raise AccountingError(
                    "PERIOD_NOT_OPEN", "취득 전표의 회계기간이 열려 있어야 합니다.", 409
                )
            for row in uow.assets.list(company):
                if (
                    row.asset_code == value.asset_code
                    or row.acquisition_journal_id == acquisition.id
                    or row.asset_account_id == value.accumulated_account_id
                    or row.accumulated_account_id == value.asset_account_id
                ):
                    raise StateConflict()
            latest = uow.assets.latest_run_date(value.company_id)
            if latest and value.acquisition_date <= latest:
                raise AccountingError(
                    "ASSET_HISTORY_LOCKED",
                    "이미 계산한 상각기간 이후의 자산만 등록할 수 있습니다.",
                    409,
                )
            if (
                acquisition.source_type in ("ASSET", "REVERSAL")
                or acquisition.status != "POSTED"
                or uow.assets.is_reversed(value.company_id, acquisition.id)
            ):
                raise AccountingError(
                    "ASSET_ACQUISITION_NOT_POSTED", "확정된 취득 전표가 필요합니다.", 409
                )
            asset_amount = sum(
                (
                    line.debit_amount - line.credit_amount
                    for line in acquisition.lines
                    if line.account_id == value.asset_account_id
                ),
                Decimal(0),
            )
            if (
                acquisition.entry_date != value.acquisition_date
                or asset_amount != value.acquisition_cost
            ):
                raise AccountingError(
                    "ASSET_ACQUISITION_MISMATCH", "취득일과 자산계정 금액이 전표와 다릅니다."
                )
            for resource, kind in (
                (value.asset_account_id, "ASSET"),
                (value.accumulated_account_id, "ASSET"),
                (value.expense_account_id, "EXPENSE"),
            ):
                account = uow.accounts.get(company_id=value.company_id, resource_id=resource)
                if account is None:
                    raise ResourceNotFound()
                if (
                    account.account_type != kind
                    or account.status != "ACTIVE"
                    or not account.posting_allowed
                ):
                    raise AccountingError(
                        "ASSET_ACCOUNT_INVALID", "자산·누계액·비용 계정 구분을 확인해 주세요."
                    )
            uow.assets.add_asset(value)
            # 최초 응답도 재시도와 같은 NUMERIC 소수 자릿수를 사용한다.
            saved = uow.assets.get(company, value.id)
            if saved is None:
                raise StateConflict()
            return saved

    def get_run(self, actor: Principal, company: UUID, resource: UUID) -> DepreciationRun:
        with self.factory() as uow:
            require_company(uow, actor, company, "asset.read")
            value = uow.assets.get_run(company, resource)
            if value is None:
                raise ResourceNotFound()
            return value

    def calculate(
        self,
        actor: Principal,
        company: UUID,
        period_id: UUID,
        key: str,
        expected_version: int,
        expected_digest: str,
    ) -> DepreciationRun:
        with self.factory() as uow:
            require_company(uow, actor, company, "asset.depreciation.run")
            require_company(uow, actor, company, "journal.propose")
            uow.lock_period(company, period_id)
            period = uow.periods.get(company_id=company, resource_id=period_id)
            if period is None:
                raise ResourceNotFound()
            # 계정 잠금을 잡는 사이 자산이 추가되면 새 목록으로 다시 검토해야 한다.
            assets = uow.assets.list(company)
            uow.lock_accounts(
                company,
                tuple(
                    account
                    for asset in assets
                    for account in (asset.expense_account_id, asset.accumulated_account_id)
                ),
            )
            uow.dimensions.lock_scope(company)
            replay_id = uow.assets.replay(
                company,
                actor.user_id,
                "run",
                key,
                value_digest((period_id, expected_version, expected_digest)),
            )
            if replay_id:
                saved = uow.assets.get_run(company, replay_id)
                if saved is None:
                    raise StateConflict()
                return saved
            if uow.assets.run(company, period_id):
                raise AccountingError("DEPRECIATION_ALREADY_RUN", "이미 계산한 기간입니다.", 409)
            if (
                period.version != expected_version
                or not assets
                or assets != uow.assets.list(company)
                or expected_digest != register_digest(assets, uow.assets.policies(company))
            ):
                raise VersionConflict()
            if period.status != "OPEN":
                raise AccountingError(
                    "PERIOD_NOT_OPEN", "열린 회계기간에만 상각을 계산할 수 있습니다.", 409
                )
            if period.start_date != date(period.end_date.year, period.end_date.month, 1) or (
                period.end_date.day
                != calendar.monthrange(period.end_date.year, period.end_date.month)[1]
            ):
                raise AccountingError(
                    "ASSET_PERIOD_INVALID", "감가상각은 완전한 달력 월 단위로 계산합니다."
                )
            latest = uow.assets.latest_run_date(company)
            if latest and latest >= period.start_date:
                raise StateConflict()
            policies = [
                p for p in uow.assets.policies(company) if p.effective_from <= period.start_date
            ]
            if not policies:
                raise AccountingError(
                    "DEPRECIATION_POLICY_MISSING", "기간에 적용되는 상각정책을 먼저 등록해 주세요."
                )
            policy = policies[-1]
            run_id = uuid4()
            lines = []
            now = uow.now()
            # 사용 개시 전 자산에는 상각 전표를 만들지 않는다.
            for asset in assets:
                if asset.status != "IN_SERVICE" or asset.in_service_date > period.end_date:
                    continue
                if uow.assets.is_reversed(company, asset.acquisition_journal_id):
                    raise AccountingError(
                        "ASSET_SOURCE_REVERSED", "취득 전표의 역분개를 먼저 대사해 주세요.", 409
                    )
                opening = uow.assets.opening(company, asset.id, period.start_date)
                # 이전 달 누락분이나 정책 변경 차이를 이번 달 비용에 임의로 합산하지 않는다.
                previous = cumulative_depreciation(
                    asset, policy, period.start_date - timedelta(days=1)
                )
                if previous != opening:
                    raise AccountingError(
                        "ASSET_OPENING_MISMATCH", "전월 상각 누계와 적용 정책을 확인하세요.", 409
                    )
                target = cumulative_depreciation(asset, policy, period.end_date)
                if target < opening:
                    raise AccountingError(
                        "ASSET_POLICY_CONFLICT", "누계액 감소는 별도 정정 검토가 필요합니다.", 409
                    )
                amount = target - opening
                journal_id = uuid4() if amount else None
                line = DepreciationLine(
                    id=uuid4(),
                    company_id=company,
                    depreciation_run_id=run_id,
                    fixed_asset_id=asset.id,
                    opening_accumulated=opening,
                    current_depreciation=amount,
                    closing_accumulated=opening + amount,
                    carrying_amount=asset.acquisition_cost - opening - amount,
                    proposed_journal_id=journal_id,
                )
                if journal_id:
                    journal = Journal(
                        id=journal_id,
                        company_id=company,
                        accounting_period_id=period_id,
                        entry_date=period.end_date,
                        description=f"감가상각 {asset.asset_code}",
                        source_type="ASSET",
                        proposal_origin="DETERMINISTIC",
                        status="DRAFT",
                        version=1,
                        created_by=actor.user_id,
                        created_at=now,
                        updated_at=now,
                        lines=(
                            JournalLine(
                                id=uuid4(),
                                line_no=1,
                                account_id=asset.expense_account_id,
                                debit_amount=amount,
                                credit_amount=Decimal(0),
                            ),
                            JournalLine(
                                id=uuid4(),
                                line_no=2,
                                account_id=asset.accumulated_account_id,
                                debit_amount=Decimal(0),
                                credit_amount=amount,
                            ),
                        ),
                    )
                    validate_journal(uow, journal)
                    uow.journals.add(journal)
                lines.append(line)
            if not lines:
                raise StateConflict()
            total = money(sum((line.current_depreciation for line in lines), Decimal(0)))
            value = DepreciationRun(
                id=run_id,
                company_id=company,
                period_id=period_id,
                policy_id=policy.id,
                policy_version=policy.version,
                status="CALCULATED",
                total_amount=total,
                created_by=actor.user_id,
                created_at=now,
                lines=tuple(lines),
            )
            uow.assets.add_run(value)
            persisted = uow.assets.get_run(company, value.id)
            if persisted is None:
                raise StateConflict()
            return persisted
