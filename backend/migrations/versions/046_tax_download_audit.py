"""세무 검토자료 다운로드 허용 이력을 변경 불가능한 상태로 보관한다."""

import sqlalchemy as sa
from alembic import op

revision = "046_tax_download_audit"
down_revision = "045_tax_book_review"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tax_package_downloads",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("period_id", sa.Uuid(), nullable=False),
        sa.Column(
            "actor_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("package_id", sa.Uuid(), nullable=False, index=True),
        sa.Column("source_digest", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id", "period_id", "source_digest", "package_id"],
            [
                "tax_preparation_events." + key
                for key in ("company_id", "period_id", "source_digest", "id")
            ],
            ondelete="RESTRICT",
        ),
    )
    op.execute("""CREATE FUNCTION protect_tax_download() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'immutable tax package download'; END; $$""")
    op.execute("""CREATE TRIGGER protect_tax_download BEFORE UPDATE OR DELETE
        ON tax_package_downloads
        FOR EACH ROW EXECUTE FUNCTION protect_tax_download()""")


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM tax_package_downloads)")):
        raise RuntimeError("다운로드 감사 이력 이관이 필요합니다.")
    op.drop_table("tax_package_downloads")
    op.execute("DROP FUNCTION protect_tax_download()")
