"""e024:节点记录一键接入用过的 SSH 连接信息。

- open_workd_node.ssh_target_json:{host, port, user, auth, key_path} 的 JSON;
  只存「怎么连」,不存密码与私钥内容(私钥只记路径)。手动接入的节点为 NULL。

Revision ID: e024
Revises: e023
Create Date: 2026-12-11
"""

import sqlalchemy as sa
from alembic import op

revision: str = "e024"
down_revision: str | None = "e023"
branch_labels: str | None = None
depends_on: str | None = None

TABLE = "open_workd_node"
COLUMN = "ssh_target_json"


def _columns() -> set[str]:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(TABLE):
        return set()
    return {column["name"] for column in inspector.get_columns(TABLE)}


def upgrade() -> None:
    # 幂等守卫:全新库由 create_all 直接建出最新列
    columns = _columns()
    if columns and COLUMN not in columns:
        with op.batch_alter_table(TABLE) as batch:
            batch.add_column(sa.Column(COLUMN, sa.Text(), nullable=True))


def downgrade() -> None:
    if COLUMN in _columns():
        with op.batch_alter_table(TABLE) as batch:
            batch.drop_column(COLUMN)
