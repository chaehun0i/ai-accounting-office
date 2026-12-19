"""정산 명세 포함 여부를 생성 시점의 세무 패키지에 고정한다."""

import sqlalchemy as sa
from alembic import op

revision = "043_tax_payment_scope"
down_revision = "042_asset_register"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "tax_preparation_events",
        sa.Column("includes_settlements", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    # 기존 버전으로 돌아가면 정산 상세 권한 검사가 사라지므로 보호 표식을 버리지 않는다.
    if op.get_bind().scalar(
        sa.text("SELECT EXISTS (SELECT 1 FROM tax_preparation_events WHERE includes_settlements)")
    ):
        raise RuntimeError("정산 명세가 있는 패키지의 접근 정책을 먼저 이관하세요.")
    op.drop_column("tax_preparation_events", "includes_settlements")
