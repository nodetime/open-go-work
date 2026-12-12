"""e030:IM 端点资料(会话类型、显示名)。

IM 页要把会话/群列成人能认的清单:kind(p2p|group)与 display_name 由入站消息采集,首条消息前为空。

Revision ID: e030
Revises: e029
Create Date: 2026-12-12
"""

import sqlalchemy as sa
from alembic import op

revision: str = "e030"
down_revision: str | None = "e029"
branch_labels: str | None = None
depends_on: str | None = None

TABLE = "im_endpoint"
COLUMNS = (
    sa.Column("kind", sa.String(8), nullable=False, server_default=""),
    sa.Column("display_name", sa.String(64), nullable=False, server_default=""),
)


def _existing_columns() -> set[str]:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(TABLE):
        return set()
    return {c["name"] for c in inspector.get_columns(TABLE)}


def upgrade() -> None:
    # 幂等:全新库由 create_all 直接建出带这两列的表;表不存在(极老库)也不报错
    existing = _existing_columns()
    if not existing:
        return
    for column in COLUMNS:
        if column.name not in existing:
            op.add_column(TABLE, column)


def downgrade() -> None:
    existing = _existing_columns()
    for column in COLUMNS:
        if column.name in existing:
            op.drop_column(TABLE, column.name)
