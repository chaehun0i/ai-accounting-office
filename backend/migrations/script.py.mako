"""${message}

리비전: ${up_revision}
이전 리비전: ${down_revision | comma,n}
"""

from collections.abc import Sequence
from alembic import op
import sqlalchemy as sa
${imports if imports else ""}

# 이전 리비전은 적용 순서를 결정하므로 생성 후 실제 선행 변경과 대조한다.
revision: str = ${repr(up_revision)}
down_revision: str | Sequence[str] | None = ${repr(down_revision)}
branch_labels: str | Sequence[str] | None = ${repr(branch_labels)}
depends_on: str | Sequence[str] | None = ${repr(depends_on)}


def upgrade() -> None:
    ${upgrades if upgrades else "pass"}


def downgrade() -> None:
    ${downgrades if downgrades else "pass"}
