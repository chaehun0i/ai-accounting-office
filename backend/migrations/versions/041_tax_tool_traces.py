"""Keep tax tool traces separate from tax reviews."""

import sqlalchemy as sa
from alembic import op

revision = "041_tax_tool_traces"
down_revision = "040_tax_preparation_events"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_tax_event_source",
        "tax_preparation_events",
        ["company_id", "period_id", "source_digest", "id"],
    )
    op.create_table(
        "tax_tool_traces",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("period_id", sa.Uuid(), nullable=False),
        sa.Column(
            "actor_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("source_digest", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tool_code", sa.String(40), nullable=False),
        sa.Column("package_id", sa.Uuid()),
        sa.ForeignKeyConstraint(
            ["company_id", "period_id"],
            ["tax_periods.company_id", "tax_periods.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "period_id", "source_digest", "package_id"],
            [
                "tax_preparation_events." + field
                for field in ("company_id", "period_id", "source_digest", "id")
            ],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("package_id"),
        sa.CheckConstraint(
            "(tool_code = 'tax.preparation.validate' AND package_id IS NULL) OR "
            "(tool_code = 'tax.preparation.package.create' AND package_id IS NOT NULL)",
            name="target",
        ),
    )


def downgrade() -> None:
    op.drop_table("tax_tool_traces")
    op.drop_constraint("uq_tax_event_source", "tax_preparation_events", type_="unique")
