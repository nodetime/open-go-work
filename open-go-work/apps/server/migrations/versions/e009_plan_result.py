"""plan_request 加 result 列:Web 版批准执行后的结果文本落库(微信版走回复不落)。

状态机值域随之扩展(pending/running/done/failed/cancelled/expired/superseded),
SQLite 无枚举约束,纯文档层面;ORM 与本迁移同列对齐(e008 的教训)。

Revision ID: e009
Revises: e008
Create Date: 2026-09-24
"""

import sqlalchemy as sa
from alembic import op

revision: str = "e009"
down_revision: str | None = "e008"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column("plan_request",
                  sa.Column("result", sa.Text(), nullable=False, server_default=""))


def downgrade() -> None:
    op.drop_column("plan_request", "result")
