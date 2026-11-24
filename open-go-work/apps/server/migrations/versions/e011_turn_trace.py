"""e011:turn_event 加 trace_id(T1/T2 全链穿透——轮级 trace 落库,时间线可查)。

nullable + 默认空串:旧数据无 trace 语义不变;新轮由 recorder 从
contextvar 捕获写入。
"""

import sqlalchemy as sa
from alembic import op

revision: str = "e011"
down_revision: str | None = "e010"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    with op.batch_alter_table("turn_event") as t:
        t.add_column(sa.Column("trace_id", sa.Text, nullable=False, server_default=""))


def downgrade() -> None:
    with op.batch_alter_table("turn_event") as t:
        t.drop_column("trace_id")
