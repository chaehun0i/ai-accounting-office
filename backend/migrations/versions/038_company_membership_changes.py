"""Append-only membership decisions."""

import sqlalchemy as sa
from alembic import op

revision = "038_company_membership_changes"
down_revision = "037_statement_set_approval"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "company_membership_changes",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=False),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column(
            "before_role",
            sa.String(32),
            sa.ForeignKey("roles.code", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("after_role", sa.String(32), sa.ForeignKey("roles.code", ondelete="RESTRICT")),
        sa.Column("expected_version", sa.Integer(), nullable=False),
        sa.Column("permission_digest", sa.String(64), nullable=False),
        sa.Column("command_key", sa.Uuid(), nullable=False),
        sa.Column("request_event_id", sa.Uuid()),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("company_id", "id"),
        sa.UniqueConstraint("company_id", "actor_id", "command_key"),
        sa.UniqueConstraint("request_event_id"),
        sa.ForeignKeyConstraint(
            ["company_id", "user_id"],
            ["company_memberships.company_id", "company_memberships.user_id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "actor_id"],
            ["company_memberships.company_id", "company_memberships.user_id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "request_event_id"],
            ["company_membership_changes.company_id", "company_membership_changes.id"],
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "action IN ('REQUESTED','CHANGED','REVOKED','APPROVED') "
            "AND (action = 'APPROVED') = (request_event_id IS NOT NULL) "
            "AND (action = 'REVOKED') = (after_role IS NULL)",
            name=op.f("ck_company_membership_changes_action"),
        ),
        sa.CheckConstraint(
            "expected_version >= 1 AND actor_id <> user_id",
            name=op.f("ck_company_membership_changes_target"),
        ),
    )
    op.create_index(
        "ix_company_membership_changes_company_created",
        "company_membership_changes",
        ["company_id", "created_at", "id"],
    )
    op.execute("""
        CREATE TRIGGER membership_changes_append_only
        BEFORE UPDATE OR DELETE ON company_membership_changes
        FOR EACH ROW EXECUTE FUNCTION protect_audit_event()
    """)


def downgrade() -> None:
    op.drop_table("company_membership_changes")
