"""e017:approval_decision 人机决策底稿表(ADR-016 D3)。

AI 问人的每次提问与人的裁决全量落库:桥 create 即 pending 行,裁决/超时
回填终态。内存审批表仍管实时(long-poll Event);本表管事实——重启不丢,
迭代二「多项目统一决策台」直取此数据。

Revision ID: e017
Revises: e016
Create Date: 2026-12-04
"""

import sqlalchemy as sa
from alembic import op

revision: str = "e017"
down_revision: str | None = "e016"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # 幂等守卫(与 e016 同款):lifespan 的 create_all 可能先建本表
    if sa.inspect(op.get_bind()).has_table("approval_decision"):
        return
    op.create_table(
        "approval_decision",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("session_id", sa.String(128), nullable=False, server_default=""),
        sa.Column("project_id", sa.Integer(), nullable=True),
        sa.Column("sender", sa.String(128), nullable=False, server_default=""),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("tool_name", sa.String(64), nullable=False),
        sa.Column("input_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("question_text", sa.String(500), nullable=False, server_default=""),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("verdict", sa.String(8), nullable=True),
        sa.Column("answer_message", sa.Text(), nullable=False, server_default=""),
        sa.Column("decide_source", sa.String(24), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("decided_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["project_id"], ["project.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_approval_decision_session_id", "approval_decision", ["session_id"])
    op.create_index("ix_approval_decision_status", "approval_decision", ["status"])


def downgrade() -> None:
    op.drop_index("ix_approval_decision_status", table_name="approval_decision")
    op.drop_index("ix_approval_decision_session_id", table_name="approval_decision")
    op.drop_table("approval_decision")
