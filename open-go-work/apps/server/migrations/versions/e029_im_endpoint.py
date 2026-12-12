"""e029:IM 端点表(会话 -> 所有者)。

有所有者的 IM 会话按「租户+所有者」共用项目池,不再每个 sender 新建一个「默认」项目。
老数据不动:既有项目与 sender_state 保持原样,重复的「默认」由用户自行清理。

Revision ID: e029
Revises: e028
Create Date: 2026-12-12
"""

import sqlalchemy as sa
from alembic import op

revision: str = "e029"
down_revision: str | None = "e028"
branch_labels: str | None = None
depends_on: str | None = None

TABLE = "im_endpoint"


def upgrade() -> None:
    # 幂等守卫:全新库由 create_all 直接建出这张表
    if sa.inspect(op.get_bind()).has_table(TABLE):
        return
    op.create_table(
        TABLE,
        sa.Column("sender", sa.String(128), primary_key=True),
        sa.Column("channel", sa.String(16), nullable=False),
        sa.Column("tenant_id", sa.Integer(), nullable=True),
        sa.Column("owner_user_id", sa.Integer(), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)
