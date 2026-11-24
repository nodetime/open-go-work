"""项目制:project/sender_state/project_session/project_pack + 流水加项目维度。

数据迁移:旧 conversation(按人的会话)与 user_pack(按人的包开通)
各自归入该 sender 的「默认项目」,老用户微信侧无感升级。
旧表保留不删(代码不再读写,留作回滚保险)。

Revision ID: e006
Revises: e005
Create Date: 2026-09-16
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e006"
down_revision: str | None = "e005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "project",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("sender", sa.String(64), nullable=False, index=True),
        sa.Column("name", sa.String(32), nullable=False),
        sa.Column("cwd", sa.String(256), nullable=False),
        sa.Column("executor", sa.String(16), nullable=False, server_default="local"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("sender", "name"),
    )
    op.create_table(
        "sender_state",
        sa.Column("sender", sa.String(64), primary_key=True),
        sa.Column("current_project_id", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "project_session",
        sa.Column("project_id", sa.Integer(),
                  sa.ForeignKey("project.id"), primary_key=True),
        sa.Column("session_id", sa.String(128), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "project_pack",
        sa.Column("project_id", sa.Integer(),
                  sa.ForeignKey("project.id"), primary_key=True),
        sa.Column("name", sa.String(32), primary_key=True),
        sa.Column("always_on", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("granted_at", sa.DateTime(), nullable=False),
    )
    op.add_column("message_record", sa.Column("project_id", sa.Integer(), nullable=True))

    # -- 数据迁移:每人建默认项目,旧会话/包开通归入 ----------------------
    conn = op.get_bind()
    has_legacy = conn.execute(
        sa.text("SELECT name FROM sqlite_master WHERE type='table' AND name='conversation'")
    ).first()
    if not has_legacy:
        return  # 全新库无旧表,跳过数据迁移
    senders = [r[0] for r in conn.execute(sa.text("SELECT DISTINCT sender FROM conversation"))]
    for sender in senders:
        old = conn.execute(
            sa.text("SELECT session_id FROM conversation WHERE sender = :s"), {"s": sender}
        ).scalar()
        pid = conn.execute(
            sa.text(
                "INSERT INTO project (sender, name, cwd, executor, created_at) "
                "VALUES (:s, '默认', '..', 'local', CURRENT_TIMESTAMP) RETURNING id"
            ),
            {"s": sender},
        ).scalar()
        conn.execute(
            sa.text("INSERT INTO sender_state (sender, current_project_id, updated_at) "
                    "VALUES (:s, :p, CURRENT_TIMESTAMP)"),
            {"s": sender, "p": pid},
        )
        if old:
            conn.execute(
                sa.text("INSERT INTO project_session (project_id, session_id, updated_at) "
                        "VALUES (:p, :sid, CURRENT_TIMESTAMP)"),
                {"p": pid, "sid": old},
            )
        for (pack, always_on) in conn.execute(
            sa.text("SELECT name, always_on FROM user_pack WHERE sender = :s"), {"s": sender}
        ):
            conn.execute(
                sa.text("INSERT INTO project_pack (project_id, name, always_on, granted_at) "
                        "VALUES (:p, :n, :a, CURRENT_TIMESTAMP)"),
                {"p": pid, "n": pack, "a": bool(always_on)},
            )


def downgrade() -> None:
    op.drop_column("message_record", "project_id")
    op.drop_table("project_pack")
    op.drop_table("project_session")
    op.drop_table("sender_state")
    op.drop_table("project")
