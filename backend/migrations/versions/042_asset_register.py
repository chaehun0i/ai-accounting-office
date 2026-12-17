"""기표한 취득 전표와 회사별 월말 정액법 상각 명세를 연결한다."""

import sqlalchemy as sa
from alembic import op

import app.core.database.types

revision = "042_asset_register"
down_revision = "041_tax_tool_traces"
branch_labels = None
depends_on = None


def _sources(values: str) -> None:
    name = op.f("ck_journal_entries_source")
    op.drop_constraint(name, "journal_entries", type_="check")
    op.create_check_constraint(name, "journal_entries", values)


def upgrade() -> None:
    _sources("source_type IN ('MANUAL','TRANSACTION','OPENING','REVERSAL','CLOSING','ASSET')")
    op.create_table(
        "fixed_asset_policies",
        sa.Column("request_key", sa.String(length=200), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("company_id", app.core.database.types.ResourceUUID(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("proration", sa.String(length=20), nullable=False),
        sa.Column("acquisition_month", sa.String(length=20), nullable=False),
        sa.Column("created_by", app.core.database.types.ResourceUUID(), nullable=False),
        sa.Column("created_at", app.core.database.types.UTCDateTime(), nullable=False),
        sa.Column("id", app.core.database.types.ResourceUUID(), nullable=False),
        sa.CheckConstraint(
            "acquisition_month IN ('FULL','NEXT_MONTH')",
            name=op.f("ck_fixed_asset_policies_acquisition_month"),
        ),
        sa.CheckConstraint(
            "proration IN ('MONTHLY','DAILY')", name=op.f("ck_fixed_asset_policies_proration")
        ),
        sa.CheckConstraint(
            "extract(day from effective_from)=1",
            name=op.f("ck_fixed_asset_policies_effective_from"),
        ),
        sa.CheckConstraint("version >= 1", name=op.f("ck_fixed_asset_policies_version")),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["companies.id"],
            name=op.f("fk_fixed_asset_policies_company_id_companies"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_fixed_asset_policies_created_by_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_fixed_asset_policies")),
        sa.UniqueConstraint(
            "company_id",
            "created_by",
            "request_key",
            name=op.f("uq_fixed_asset_policies_company_id_created_by_request_key"),
        ),
        sa.UniqueConstraint(
            "company_id",
            "effective_from",
            name=op.f("uq_fixed_asset_policies_company_id_effective_from"),
        ),
        sa.UniqueConstraint(
            "company_id",
            "id",
            "version",
            name=op.f("uq_fixed_asset_policies_company_id_id_version"),
        ),
        sa.UniqueConstraint(
            "company_id", "version", name=op.f("uq_fixed_asset_policies_company_id_version")
        ),
    )
    op.create_table(
        "fixed_assets",
        sa.Column("request_key", sa.String(length=200), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("company_id", app.core.database.types.ResourceUUID(), nullable=False),
        sa.Column("asset_code", sa.String(length=40), nullable=False),
        sa.Column("asset_name", sa.String(length=200), nullable=False),
        sa.Column("asset_class", sa.String(length=60), nullable=False),
        sa.Column("acquisition_date", sa.Date(), nullable=False),
        sa.Column("in_service_date", sa.Date(), nullable=False),
        sa.Column(
            "acquisition_cost",
            app.core.database.types.MoneyNumeric(),
            nullable=False,
        ),
        sa.Column(
            "residual_value",
            app.core.database.types.MoneyNumeric(),
            nullable=False,
        ),
        sa.Column("useful_life_months", sa.Integer(), nullable=False),
        sa.Column("depreciation_method", sa.String(length=30), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("asset_account_id", app.core.database.types.ResourceUUID(), nullable=False),
        sa.Column("accumulated_account_id", app.core.database.types.ResourceUUID(), nullable=False),
        sa.Column("expense_account_id", app.core.database.types.ResourceUUID(), nullable=False),
        sa.Column("acquisition_journal_id", app.core.database.types.ResourceUUID(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_by", app.core.database.types.ResourceUUID(), nullable=False),
        sa.Column("created_at", app.core.database.types.UTCDateTime(), nullable=False),
        sa.Column("id", app.core.database.types.ResourceUUID(), nullable=False),
        sa.CheckConstraint(
            "asset_code ~ '^[A-Z0-9][A-Z0-9_-]{0,39}$'", name=op.f("ck_fixed_assets_code")
        ),
        sa.CheckConstraint(
            "depreciation_method='STRAIGHT_LINE' AND status='IN_SERVICE' AND version=1",
            name=op.f("ck_fixed_assets_state"),
        ),
        sa.CheckConstraint(
            "acquisition_cost > 0 AND residual_value >= 0 AND residual_value <= acquisition_cost",
            name=op.f("ck_fixed_assets_amounts"),
        ),
        sa.CheckConstraint(
            "asset_account_id <> accumulated_account_id "
            "AND asset_account_id <> expense_account_id "
            "AND accumulated_account_id <> expense_account_id",
            name=op.f("ck_fixed_assets_accounts"),
        ),
        sa.CheckConstraint(
            "in_service_date >= acquisition_date", name=op.f("ck_fixed_assets_dates")
        ),
        sa.CheckConstraint(
            "useful_life_months BETWEEN 1 AND 1200", name=op.f("ck_fixed_assets_life")
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "accumulated_account_id"],
            ["chart_of_accounts.company_id", "chart_of_accounts.id"],
            name=op.f("fk_fixed_assets_company_id_accumulated_account_id_chart_of_accounts"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "acquisition_journal_id"],
            ["journal_entries.company_id", "journal_entries.id"],
            name=op.f("fk_fixed_assets_company_id_acquisition_journal_id_journal_entries"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "asset_account_id"],
            ["chart_of_accounts.company_id", "chart_of_accounts.id"],
            name=op.f("fk_fixed_assets_company_id_asset_account_id_chart_of_accounts"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "expense_account_id"],
            ["chart_of_accounts.company_id", "chart_of_accounts.id"],
            name=op.f("fk_fixed_assets_company_id_expense_account_id_chart_of_accounts"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["companies.id"],
            name=op.f("fk_fixed_assets_company_id_companies"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_fixed_assets_created_by_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_fixed_assets")),
        sa.UniqueConstraint(
            "company_id",
            "acquisition_journal_id",
            name=op.f("uq_fixed_assets_company_id_acquisition_journal_id"),
        ),
        sa.UniqueConstraint(
            "company_id", "asset_code", name=op.f("uq_fixed_assets_company_id_asset_code")
        ),
        sa.UniqueConstraint(
            "company_id",
            "created_by",
            "request_key",
            name=op.f("uq_fixed_assets_company_id_created_by_request_key"),
        ),
        sa.UniqueConstraint("company_id", "id", name=op.f("uq_fixed_assets_company_id_id")),
    )
    op.create_table(
        "depreciation_runs",
        sa.Column("request_key", sa.String(length=200), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("company_id", app.core.database.types.ResourceUUID(), nullable=False),
        sa.Column("period_id", app.core.database.types.ResourceUUID(), nullable=False),
        sa.Column("policy_id", app.core.database.types.ResourceUUID(), nullable=False),
        sa.Column("policy_version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column(
            "total_amount",
            app.core.database.types.MoneyNumeric(),
            nullable=False,
        ),
        sa.Column("created_by", app.core.database.types.ResourceUUID(), nullable=False),
        sa.Column("created_at", app.core.database.types.UTCDateTime(), nullable=False),
        sa.Column("id", app.core.database.types.ResourceUUID(), nullable=False),
        sa.CheckConstraint(
            "status='CALCULATED' AND total_amount >= 0", name=op.f("ck_depreciation_runs_state")
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "period_id"],
            ["accounting_periods.company_id", "accounting_periods.id"],
            name=op.f("fk_depreciation_runs_company_id_period_id_accounting_periods"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "policy_id", "policy_version"],
            [
                "fixed_asset_policies.company_id",
                "fixed_asset_policies.id",
                "fixed_asset_policies.version",
            ],
            name=op.f(
                "fk_depreciation_runs_company_id_policy_id_policy_version_fixed_asset_policies"
            ),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_depreciation_runs_created_by_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_depreciation_runs")),
        sa.UniqueConstraint(
            "company_id",
            "created_by",
            "request_key",
            name=op.f("uq_depreciation_runs_company_id_created_by_request_key"),
        ),
        sa.UniqueConstraint("company_id", "id", name=op.f("uq_depreciation_runs_company_id_id")),
        sa.UniqueConstraint(
            "company_id", "period_id", name=op.f("uq_depreciation_runs_company_id_period_id")
        ),
    )
    op.create_table(
        "depreciation_lines",
        sa.Column("company_id", app.core.database.types.ResourceUUID(), nullable=False),
        sa.Column("depreciation_run_id", app.core.database.types.ResourceUUID(), nullable=False),
        sa.Column("fixed_asset_id", app.core.database.types.ResourceUUID(), nullable=False),
        sa.Column(
            "opening_accumulated",
            app.core.database.types.MoneyNumeric(),
            nullable=False,
        ),
        sa.Column(
            "current_depreciation",
            app.core.database.types.MoneyNumeric(),
            nullable=False,
        ),
        sa.Column(
            "closing_accumulated",
            app.core.database.types.MoneyNumeric(),
            nullable=False,
        ),
        sa.Column(
            "carrying_amount",
            app.core.database.types.MoneyNumeric(),
            nullable=False,
        ),
        sa.Column("proposed_journal_id", app.core.database.types.ResourceUUID(), nullable=True),
        sa.Column("id", app.core.database.types.ResourceUUID(), nullable=False),
        sa.CheckConstraint(
            "(current_depreciation=0 AND proposed_journal_id IS NULL) "
            "OR (current_depreciation>0 AND proposed_journal_id IS NOT NULL)",
            name=op.f("ck_depreciation_lines_journal"),
        ),
        sa.CheckConstraint(
            "closing_accumulated=opening_accumulated+current_depreciation",
            name=op.f("ck_depreciation_lines_bridge"),
        ),
        sa.CheckConstraint(
            "opening_accumulated >= 0 AND current_depreciation >= 0 AND carrying_amount >= 0",
            name=op.f("ck_depreciation_lines_amounts"),
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "depreciation_run_id"],
            ["depreciation_runs.company_id", "depreciation_runs.id"],
            name=op.f("fk_depreciation_lines_company_id_depreciation_run_id_depreciation_runs"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "fixed_asset_id"],
            ["fixed_assets.company_id", "fixed_assets.id"],
            name=op.f("fk_depreciation_lines_company_id_fixed_asset_id_fixed_assets"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "proposed_journal_id"],
            ["journal_entries.company_id", "journal_entries.id"],
            name=op.f("fk_depreciation_lines_company_id_proposed_journal_id_journal_entries"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_depreciation_lines")),
        sa.UniqueConstraint(
            "depreciation_run_id",
            "fixed_asset_id",
            name=op.f("uq_depreciation_lines_depreciation_run_id_fixed_asset_id"),
        ),
        sa.UniqueConstraint(
            "proposed_journal_id", name=op.f("uq_depreciation_lines_proposed_journal_id")
        ),
    )


def downgrade() -> None:
    # 기표 이력이 남은 경우 제약 복원부터 실패시켜 이력을 지우지 않는다.
    _sources("source_type IN ('MANUAL','TRANSACTION','OPENING','REVERSAL','CLOSING')")
    for table in (
        "depreciation_lines",
        "depreciation_runs",
        "fixed_assets",
        "fixed_asset_policies",
    ):
        op.drop_table(table)
