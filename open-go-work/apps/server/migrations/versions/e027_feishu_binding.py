"""e027:飞书绑定表。

- feishu_binding:扫码创建的飞书机器人凭证 + 所有者 + 群内响应策略(默认所有人)。
  一期单机器人;app_secret 入库,接口永不回显。

Revision ID: e027
Revises: e026
Create Date: 2026-12-11
"""

import sqlalchemy as sa
from alembic import op

revision: str = "e027"
down_revision: str | None = "e026"
branch_labels: str | None = None
depends_on: str | None = None

TABLE = "feishu_binding"


def upgrade() -> None:
    # 幂等守卫:全新库由 create_all 直接建出这张表
    if sa.inspect(op.get_bind()).has_table(TABLE):
        return
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("app_id", sa.String(64), nullable=False, unique=True),
        sa.Column("app_secret", sa.String(128), nullable=False),
        sa.Column("brand", sa.String(16), nullable=False, server_default="feishu"),
        sa.Column("owner_open_id", sa.String(64), nullable=False),
        sa.Column("bot_open_id", sa.String(64), nullable=True),
        sa.Column("tenant_id", sa.Integer(), nullable=True),
        sa.Column("owner_user_id", sa.Integer(), nullable=True),
        sa.Column("group_scope", sa.String(16), nullable=False, server_default="everyone"),
        sa.Column("allowlist_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)
