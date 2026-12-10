"""e021:机器与项目模型——节点加标签/模型来源/工作目录白名单,项目加归属节点。

- open_workd_node.label:local|remote,接入时由用户选,详情页可改
- open_workd_node.model_source:gateway|subscription(D15)
- open_workd_node.work_dirs_json:节点 node.hello 最近上报的工作目录白名单,
  使控制面在节点离线时也能校验远端项目 cwd
- project.node_id:归属节点,空 = 服务器(现有项目全部保持为空)

Revision ID: e021
Revises: e020
Create Date: 2026-12-10
"""

import sqlalchemy as sa
from alembic import op

revision: str = "e021"
down_revision: str | None = "e020"
branch_labels: str | None = None
depends_on: str | None = None

PROJECT_NODE_FK = "fk_project_node_id_open_workd_node"


def _columns(table: str) -> set[str]:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(table):
        return set()
    return {column["name"] for column in inspector.get_columns(table)}


def upgrade() -> None:
    # 幂等守卫:全新库由 create_all 直接建出最新列
    node_columns = _columns("open_workd_node")
    with op.batch_alter_table("open_workd_node") as batch:
        if "label" not in node_columns:
            batch.add_column(
                sa.Column("label", sa.String(16), nullable=False, server_default="remote")
            )
        if "model_source" not in node_columns:
            batch.add_column(
                sa.Column("model_source", sa.String(16), nullable=False, server_default="gateway")
            )
        if "work_dirs_json" not in node_columns:
            batch.add_column(sa.Column("work_dirs_json", sa.Text(), nullable=True))
    project_columns = _columns("project")
    # project 表不存在(只回放到 e020 的空库)时无可迁移,留给 create_all
    if project_columns and "node_id" not in project_columns:
        with op.batch_alter_table("project") as batch:
            batch.add_column(sa.Column("node_id", sa.Integer(), nullable=True))
            batch.create_foreign_key(PROJECT_NODE_FK, "open_workd_node", ["node_id"], ["id"])


def downgrade() -> None:
    with op.batch_alter_table("project") as batch:
        batch.drop_constraint(PROJECT_NODE_FK, type_="foreignkey")
        batch.drop_column("node_id")
    with op.batch_alter_table("open_workd_node") as batch:
        batch.drop_column("work_dirs_json")
        batch.drop_column("model_source")
        batch.drop_column("label")
