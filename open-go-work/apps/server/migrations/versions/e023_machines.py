"""e023:机器与项目模型——节点加标签/模型来源/工作目录白名单,项目加归属节点。

- open_workd_node.label:local|remote,接入时由用户选,详情页可改
- open_workd_node.model_source:gateway|subscription(D15)
- open_workd_node.work_dirs_json:节点 node.hello 最近上报的工作目录白名单,
  使控制面在节点离线时也能校验远端项目 cwd
- project.node_id:归属节点,空 = 服务器(现有项目全部保持为空)

Revision ID: e023
Revises: e022
Create Date: 2026-12-10
"""

import sqlalchemy as sa
from alembic import op

revision: str = "e023"
down_revision: str | None = "e022"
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
    # project 表不存在(只回放到 e022 的空库)时无可迁移,留给 create_all
    if project_columns and "node_id" not in project_columns:
        with op.batch_alter_table("project") as batch:
            batch.add_column(sa.Column("node_id", sa.Integer(), nullable=True))
            batch.create_foreign_key(PROJECT_NODE_FK, "open_workd_node", ["node_id"], ["id"])


def downgrade() -> None:
    # 全新库由 create_all 建出(无具名外键,stamp 到 head):按实际存在的约束/列回退,
    # 否则 drop_constraint 在 SQLite batch 模式下对不存在的外键直接报错
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "node_id" in _columns("project"):
        foreign_keys = {fk.get("name") for fk in inspector.get_foreign_keys("project")}
        with op.batch_alter_table("project") as batch:
            if PROJECT_NODE_FK in foreign_keys:
                batch.drop_constraint(PROJECT_NODE_FK, type_="foreignkey")
            batch.drop_column("node_id")
    node_columns = _columns("open_workd_node")
    dropped = [c for c in ("work_dirs_json", "model_source", "label") if c in node_columns]
    if dropped:
        with op.batch_alter_table("open_workd_node") as batch:
            for column in dropped:
                batch.drop_column(column)
