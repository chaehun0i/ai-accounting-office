"""장부 검토 기간을 추가하고 기존 검토 이력의 손실을 차단한다."""

import sqlalchemy as sa
from alembic import op

revision = "045_tax_book_review"
down_revision = "044_tax_asset_scope"
branch_labels = None
depends_on = None


def _scope(condition: str) -> None:
    name = op.f("ck_tax_periods_type")
    op.drop_constraint(name, "tax_periods", type_="check")
    op.create_check_constraint(name, "tax_periods", condition)


def upgrade() -> None:
    _scope("tax_type IN ('VAT','WITHHOLDING','INCOME','CORPORATE')")


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM tax_periods WHERE tax_type IN ('INCOME','CORPORATE'))"
        )
    ):
        raise RuntimeError("장부 검토 이력을 먼저 이관하세요.")
    _scope("tax_type IN ('VAT','WITHHOLDING')")
