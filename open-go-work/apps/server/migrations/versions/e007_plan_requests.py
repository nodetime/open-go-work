"""Plan 模式:待审批方案表。

/plan 任务 → 出方案存 pending(含 plan 会话 id 与工作区);
回「批准」resume 同一会话执行,「取消」丢弃,24 小时惰性过期。

Revision ID: e007
Revises: e006
Create Date: 2026-09-18
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e007"
down_revision: str | None = "e006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "plan_request",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("sender", sa.String(64), nullable=False, index=True),
        sa.Column("plan_text", sa.Text(), nullable=False),
        sa.Column("session_id", sa.String(128), nullable=True),
        sa.Column("cwd", sa.String(256), nullable=True),
        sa.Column(
            "status", sa.String(16), nullable=False, server_default="pending"
        ),  # pending/approved/cancelled/expired
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("plan_request")
