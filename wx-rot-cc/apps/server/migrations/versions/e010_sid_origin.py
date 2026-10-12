"""chat_session 加 sid_origin 列(ADR-007 D6):会话 id 签发者留痕。

存量回填 'cc'(CC 自产语义);平台派生的新线写 'platform'。
迁移可观测 + 排障分流:一条 GROUP BY 看切换进度。

Revision ID: e010
Revises: e009
Create Date: 2026-10-12
"""

import sqlalchemy as sa
from alembic import op

revision: str = "e010"
down_revision: str | None = "e009"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column("chat_session",
                  sa.Column("sid_origin", sa.String(16), nullable=False,
                            server_default="cc"))


def downgrade() -> None:
    op.drop_column("chat_session", "sid_origin")
