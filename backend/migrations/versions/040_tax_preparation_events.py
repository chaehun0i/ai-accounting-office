"""Store tax preparation reviews and immutable package references."""

import sqlalchemy as sa
from alembic import op

revision = "040_tax_preparation_events"
down_revision = "039_accounting_pilot"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tax_preparation_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("period_id", sa.Uuid(), nullable=False),
        sa.Column(
            "actor_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("source_digest", sa.String(64), nullable=False),
        sa.Column("idempotency_key", sa.String(100), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("format", sa.String(4)),
        sa.Column("storage_object_id", sa.Uuid()),
        sa.Column("file_sha256", sa.String(64)),
        sa.ForeignKeyConstraint(
            ["company_id", "period_id"],
            ["tax_periods.company_id", "tax_periods.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "storage_object_id", "file_sha256"],
            ["storage_objects.company_id", "storage_objects.id", "storage_objects.sha256"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("company_id", "actor_id", "idempotency_key"),
        sa.CheckConstraint(
            "(format IS NULL AND storage_object_id IS NULL AND file_sha256 IS NULL) OR "
            "(format IS NOT NULL AND format IN ('CSV', 'XLSX', 'PDF') "
            "AND storage_object_id IS NOT NULL AND file_sha256 IS NOT NULL)",
            name="package_fields",
        ),
    )


def downgrade() -> None:
    op.drop_table("tax_preparation_events")
