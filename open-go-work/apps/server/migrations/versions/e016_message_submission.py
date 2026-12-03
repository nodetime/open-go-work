"""e016:message_submission 提交落库表(P5——发送即返回的记账级 durable)。

Web 链每次提交(/api/chat)一行:queued → running → settled | interrupted。
settled 吸收正常结算与失败结算(有始有终);interrupted 两种来源:后台任务
被取消(graceful shutdown)与服务重启(startup 把遗留 queued/running 批量
终态化,不自动重投——重启常是发版,重投等于重复执行)。

Revision ID: e016
Revises: e015
Create Date: 2026-12-03
"""

import sqlalchemy as sa
from alembic import op

revision: str = "e016"
down_revision: str | None = "e015"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # 幂等守卫:main.py lifespan 前段的 create_all 会先建本表(与既有安全网
    # 同款)——老库(e015)上若服务先于 alembic 启动,表已存在,再跑本迁移会
    # "table already exists" 且把启动迁移卡死。已建即跳过(评审实弹复现)
    if sa.inspect(op.get_bind()).has_table("message_submission"):
        return
    op.create_table(
        "message_submission",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("session_id", sa.Integer(), nullable=False),
        sa.Column("turn_no", sa.Integer(), nullable=False),
        sa.Column("msg_uuid", sa.Text(), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("detail", sa.Text(), nullable=False),
        sa.Column("submitted_at", sa.DateTime(), nullable=False),
        sa.Column("settled_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_message_submission_session_id", "message_submission", ["session_id"])
    op.create_index("ix_message_submission_state", "message_submission", ["state"])


def downgrade() -> None:
    op.drop_index("ix_message_submission_state", table_name="message_submission")
    op.drop_index("ix_message_submission_session_id", table_name="message_submission")
    op.drop_table("message_submission")
