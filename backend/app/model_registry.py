"""Alembic과 조립 계층에서만 업무 메타데이터를 명시적으로 등록합니다."""

from app.identity.sessions.infrastructure.models import (
    IdentitySecurityEventModel,
    RefreshSessionModel,
)
from app.identity.users.infrastructure.models import UserModel

__all__ = ["UserModel", "RefreshSessionModel", "IdentitySecurityEventModel"]

from app.companies.infrastructure.models import (
    CompanyModel,
    InvitationModel,
    MembershipModel,
    PermissionModel,
    RoleModel,
    RolePermissionModel,
    TenantModel,
)
from app.jobs.infrastructure import models as runtime_models  # noqa: F401, E402

__all__ += [
    "CompanyModel",
    "TenantModel",
    "RoleModel",
    "PermissionModel",
    "RolePermissionModel",
    "MembershipModel",
    "InvitationModel",
]

# 회계 Master 모델은 명시적으로 등록하고 import 시 연결하지 않습니다.
from app.accounting.accounts.infrastructure import models as accounts_models  # noqa: F401, E402
from app.accounting.control_accounts.infrastructure import (  # noqa: E402
    models as control_account_models,  # noqa: F401, E402
)
from app.accounting.dimensions.infrastructure import models as dimension_models  # noqa: F401, E402
from app.accounting.journals.infrastructure import models as journal_models  # noqa: F401, E402
from app.accounting.opening_balances.infrastructure import (  # noqa: E402
    models as opening_models,  # noqa: F401, E402
)
from app.accounting.periods.infrastructure import models as periods_models  # noqa: F401, E402
from app.accounting.sequences.infrastructure import models as sequences_models  # noqa: F401, E402
from app.accounting.settings.infrastructure import models as settings_models  # noqa: F401, E402
from app.accounting.templates.infrastructure import models as templates_models  # noqa: F401, E402
from app.accounting.transactions.infrastructure import (  # noqa: E402
    models as transaction_models,  # noqa: F401, E402
)
from app.approvals.infrastructure import models as governance_models  # noqa: F401, E402
from app.assets.infrastructure import models as asset_models  # noqa: F401, E402
from app.closing.infrastructure import models as closing_models  # noqa: F401, E402
from app.evidence.infrastructure import models as evidence_models  # noqa: F401, E402
from app.finance.banking.infrastructure import models as banking_models  # noqa: F401, E402
from app.finance.invoices.infrastructure import models as invoice_models  # noqa: F401, E402
from app.finance.payables.infrastructure import models as payable_models  # noqa: F401, E402
from app.finance.receivables.infrastructure import models as receivable_models  # noqa: F401, E402
from app.finance.reconciliation.infrastructure import (  # noqa: E402
    models as reconciliation_models,  # noqa: F401, E402
)
from app.finance.settlements.infrastructure import models as settlement_models  # noqa: F401, E402
from app.intake.infrastructure import models as intake_models  # noqa: F401, E402
from app.intake.promotion.infrastructure import models as promotion_models  # noqa: F401, E402
from app.inventory import models as inventory_models  # noqa: F401, E402
from app.master_data.counterparties.infrastructure import (  # noqa: E402
    models as counterparties_models,  # noqa: F401, E402
)
from app.master_data.payment_terms.infrastructure import (  # noqa: E402
    models as payment_terms_models,  # noqa: F401, E402
)
from app.onboarding.infrastructure import models as onboarding_models  # noqa: F401, E402
from app.reporting import pilot as pilot_models  # noqa: F401, E402
from app.reporting.cash_flow import models as cash_flow_models  # noqa: F401, E402
from app.reporting.cash_flow import snapshot_models as cash_snapshot_models  # noqa: F401, E402
from app.reporting.center import models as report_center_models  # noqa: F401, E402
from app.reporting.comparatives import models as comparative_models  # noqa: F401, E402
from app.reporting.disclosures import models as disclosure_models  # noqa: F401, E402
from app.reporting.equity import models as equity_models  # noqa: F401, E402
from app.reporting.equity import review_models as equity_review_models  # noqa: F401, E402
from app.reporting.financial_statements.infrastructure import (  # noqa: E402
    models as financial_statement_models,  # noqa: F401, E402
)
from app.reporting.statement_sets import models as statement_set_models  # noqa: F401, E402
from app.reporting.statement_sets import (  # noqa: E402
    review_models as statement_set_review_models,  # noqa: F401, E402
)

# 파일과 증빙·인테이크 메타데이터를 등록합니다.
from app.storage.infrastructure import models as storage_models  # noqa: F401, E402
from app.tax import models as tax_models  # noqa: F401, E402
