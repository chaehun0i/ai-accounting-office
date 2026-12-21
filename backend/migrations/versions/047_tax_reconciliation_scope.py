"""은행·카드 대사 명세 포함 여부를 생성 시점의 세무 패키지에 고정한다."""

import sqlalchemy as sa
from alembic import op

revision = "047_tax_reconciliation_scope"
down_revision = "046_tax_download_audit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "tax_preparation_events",
        sa.Column(
            "includes_reconciliation", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
    )


def downgrade() -> None:
    # 기존 버전으로 돌아가면 은행·카드 대사 상세 권한 검사가 사라지므로 보호 표식을 버리지 않는다.
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM tax_preparation_events WHERE includes_reconciliation)"
        )
    ):
        raise RuntimeError("은행·카드 대사 명세가 있는 패키지의 접근 정책을 먼저 이관하세요.")
    op.drop_column("tax_preparation_events", "includes_reconciliation")
