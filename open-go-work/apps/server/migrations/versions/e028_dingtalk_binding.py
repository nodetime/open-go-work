"""e028:钉钉绑定表。

- dingtalk_binding:扫码创建(或手动填写)的钉钉机器人应用凭证 + 群内响应策略(默认所有人)。
  一期单机器人;client_secret 入库,接口永不回显。

Revision ID: e028
Revises: e027
Create Date: 2026-12-12
"""

import sqlalchemy as sa
from alembic import op

revision: str = "e028"
down_revision: str | None = "e027"
branch_labels: str | None = None
depends_on: str | None = None

TABLE = "dingtalk_binding"


def upgrade() -> None:
    # 幂等守卫:全新库由 create_all 直接建出这张表
    if sa.inspect(op.get_bind()).has_table(TABLE):
        return
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("client_id", sa.String(64), nullable=False, unique=True),
        sa.Column("client_secret", sa.String(128), nullable=False),
        sa.Column("tenant_id", sa.Integer(), nullable=True),
        sa.Column("owner_user_id", sa.Integer(), nullable=True),
        sa.Column("group_scope", sa.String(16), nullable=False, server_default="everyone"),
        sa.Column("allowlist_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)
