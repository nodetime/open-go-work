"""e015:turn_event 加 uuid 对账两列(P0 地基——消息级对账 ID)。

msg_uuid 进 prompt 事件行(调用方生成,随 stdin user 行顶层进 CC);
absorbed_uuids 进 result 事件行(CC 回显的 user_message_uuids,JSON 数组
字符串,按吸收顺序)。两列均可空、不回填:旧数据无对账语义不变,
视图侧统一给空列表。

Revision ID: e015
Revises: e014
Create Date: 2026-12-02
"""

import sqlalchemy as sa
from alembic import op

revision: str = "e015"
down_revision: str | None = "e014"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    with op.batch_alter_table("turn_event") as t:
        t.add_column(sa.Column("msg_uuid", sa.Text, nullable=True))
        t.add_column(sa.Column("absorbed_uuids", sa.Text, nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("turn_event") as t:
        t.drop_column("absorbed_uuids")
        t.drop_column("msg_uuid")
