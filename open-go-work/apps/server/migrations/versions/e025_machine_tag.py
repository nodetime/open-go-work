"""e025:机器标签表。

- machine_tag(machine_id, tag, position):machine_id 是 "server" 或节点编号(文本),
  服务器与节点同表;position 保存用户给的顺序。

Revision ID: e025
Revises: e024
Create Date: 2026-12-11
"""

import sqlalchemy as sa
from alembic import op

revision: str = "e025"
down_revision: str | None = "e024"
branch_labels: str | None = None
depends_on: str | None = None

TABLE = "machine_tag"


def upgrade() -> None:
    # 幂等守卫:全新库由 create_all 直接建出这张表
    if sa.inspect(op.get_bind()).has_table(TABLE):
        return
    op.create_table(
        TABLE,
        sa.Column("machine_id", sa.String(32), primary_key=True),
        sa.Column("tag", sa.String(32), primary_key=True),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)
