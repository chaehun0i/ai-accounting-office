"""Record immutable company-period Pilot checks and independent handoffs."""

import sqlalchemy as sa
from alembic import op

revision = "039_accounting_pilot"
down_revision = "038_company_membership_changes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "accounting_pilot_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "company_id",
            sa.Uuid(),
            sa.ForeignKey("companies.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "actor_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("period_id", sa.Uuid(), nullable=False),
        sa.Column("request_id", sa.Uuid()),
        sa.Column("report_id", sa.Uuid()),
        sa.Column("statement_id", sa.Uuid()),
        sa.Column("close_version", sa.Integer(), nullable=False),
        sa.Column("source_digest", sa.String(64), nullable=False),
        sa.Column("statement_digest", sa.String(64)),
        sa.Column("artifact_digest", sa.String(64)),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("idempotency_key", sa.String(100), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("reason", sa.String(1000), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("company_id", "id"),
        sa.UniqueConstraint("company_id", "actor_id", "idempotency_key"),
        sa.UniqueConstraint("company_id", "request_id"),
        *(
            sa.ForeignKeyConstraint(
                ["company_id", field], [table + ".company_id", table + ".id"], ondelete="RESTRICT"
            )
            for field, table in (
                ("request_id", "accounting_pilot_events"),
                ("period_id", "accounting_periods"),
                ("report_id", "report_generation_runs"),
                ("statement_id", "statement_set_revisions"),
            )
        ),
        sa.CheckConstraint(
            "(request_id IS NULL AND status IN ('BLOCKED','REVIEW_REQUIRED')) OR "
            "(request_id IS NOT NULL AND status IN ('PASS','REJECTED'))",
            name="status",
        ),
    )
    op.create_index(
        "ix_accounting_pilot_history",
        "accounting_pilot_events",
        ["company_id", "period_id", "created_at"],
    )
    op.create_table(
        "accounting_pilot_blockers",
        sa.Column(
            "event_id",
            sa.Uuid(),
            sa.ForeignKey("accounting_pilot_events.id", ondelete="RESTRICT"),
            primary_key=True,
        ),
        sa.Column("code", sa.String(80), primary_key=True),
    )
    op.execute("""
        CREATE FUNCTION accounting_pilot_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'Pilot evidence is immutable' USING ERRCODE='23514'; END $$;
        CREATE TRIGGER accounting_pilot_event_immutable BEFORE UPDATE OR DELETE
        ON accounting_pilot_events FOR EACH ROW EXECUTE FUNCTION accounting_pilot_immutable();
        CREATE TRIGGER accounting_pilot_blocker_immutable BEFORE UPDATE OR DELETE
        ON accounting_pilot_blockers FOR EACH ROW EXECUTE FUNCTION accounting_pilot_immutable();
    """)


def downgrade() -> None:
    op.drop_table("accounting_pilot_blockers")
    op.drop_table("accounting_pilot_events")
    op.execute("DROP FUNCTION accounting_pilot_immutable()")
