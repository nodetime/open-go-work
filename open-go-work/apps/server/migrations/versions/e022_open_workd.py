"""e022:open_workd 节点注册三表(open_workd_node / open_workd_enroll_token / open_workd_assessment)。

控制面接管远端 open-workd 节点:启动令牌(只存哈希)一次性换取节点身份,
接管评估逐次留档。

Revision ID: e022
Revises: e019
Create Date: 2026-12-10
"""

import sqlalchemy as sa
from alembic import op

revision: str = "e022"
# 云端主干已占用 e020_multitenant_base、e021_project_slug:本分支的迁移编号顺延到 e022 起。
# 合并主干之前主干的这两个迁移还不在本分支里,父版本暂指 e019;合并时把它改成 "e021"
# (只此一处),否则会出现两个 head。
down_revision: str | None = "e019"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # 幂等守卫(同 e016/e017):lifespan 的 create_all 可能先建表
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("open_workd_node"):
        op.create_table(
            "open_workd_node",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("name", sa.String(128), nullable=False),
            sa.Column("public_key", sa.String(64), nullable=False),
            sa.Column("state", sa.String(16), nullable=False),
            sa.Column("open_workd_version", sa.String(64), nullable=True),
            sa.Column("os", sa.String(64), nullable=True),
            sa.Column("arch", sa.String(64), nullable=True),
            sa.Column("node_runtime", sa.String(64), nullable=True),
            sa.Column("last_heartbeat_at", sa.DateTime(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("revoked_at", sa.DateTime(), nullable=True),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("name"),
        )
    if not inspector.has_table("open_workd_enroll_token"):
        op.create_table(
            "open_workd_enroll_token",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("token_hash", sa.String(64), nullable=False),
            sa.Column("name", sa.String(64), nullable=False),
            sa.Column("expires_at", sa.DateTime(), nullable=False),
            sa.Column("used_at", sa.DateTime(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("token_hash"),
        )
    if not inspector.has_table("open_workd_assessment"):
        op.create_table(
            "open_workd_assessment",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("node_id", sa.Integer(), nullable=False),
            sa.Column("checked_at", sa.DateTime(), nullable=False),
            sa.Column("verdict", sa.String(16), nullable=False),
            sa.Column("items_json", sa.Text(), nullable=False),
            sa.ForeignKeyConstraint(["node_id"], ["open_workd_node.id"]),
            sa.PrimaryKeyConstraint("id"),
        )


def downgrade() -> None:
    op.drop_table("open_workd_assessment")
    op.drop_table("open_workd_enroll_token")
    op.drop_table("open_workd_node")
