"""e019:turn_event 加 (session_id, turn_no) 索引。

42-agent 深审确认(12-05):begin_turn / latest_turn_no / bind_outbound /
events_before 按 turn_no 过滤/排序,turn_no 无索引时全表扫会话事件并临时
排序——生产会话 1(37,837 事件)实测 ~50ms,走索引的等价查询 0.2ms(250 倍),
且同步阻塞事件循环、随会话历史线性退化,每条消息至少付两次。

Revision ID: e019
Revises: e018
Create Date: 2026-12-05
"""

import sqlalchemy as sa
from alembic import op

revision: str = "e019"
down_revision: str | None = "e018"
branch_labels: str | None = None
depends_on: str | None = None

_TABLE = "turn_event"
_IDX = "ix_turn_event_session_turn"


def upgrade() -> None:
    # 幂等守卫(同款):索引已存在(如 create_all 后携新索引建库)则跳过
    bind = op.get_bind()
    if not sa.inspect(bind).has_table(_TABLE):
        return
    idxs = [i["name"] for i in sa.inspect(bind).get_indexes(_TABLE)]
    if _IDX in idxs:
        return
    op.create_index(_IDX, _TABLE, ["session_id", "turn_no"])


def downgrade() -> None:
    op.drop_index(_IDX, table_name=_TABLE)
