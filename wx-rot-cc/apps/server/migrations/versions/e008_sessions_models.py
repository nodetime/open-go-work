"""多会话与模型目录:chat_session/model_config + 项目当前会话指针 + 流水会话维度。

数据迁移:旧 project_session(单槽位)逐行升格为 chat_session 并回指;
相对 cwd(遗留 '..')修正为 work/p{pid} 绝对路径;env 模型值落停用种子条目。
env 种子停用的理由:运行时只认启用条目,无启用即退回 env 直连——升级零变化。

Revision ID: e008
Revises: e007
Create Date: 2026-09-23
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e008"
down_revision: str | None = "e007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "chat_session",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("project.id"),
                  nullable=False, index=True),
        sa.Column("title", sa.String(64), nullable=False, server_default=""),
        sa.Column("cc_session_id", sa.String(128), nullable=True),
        sa.Column("model_alias", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "model_config",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("alias", sa.String(64), nullable=False, unique=True),
        sa.Column("litellm_model", sa.String(128), nullable=False),
        sa.Column("base_url", sa.String(256), nullable=True),
        sa.Column("api_key", sa.String(256), nullable=True),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("is_vision", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("remark", sa.String(128), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.add_column("project",
                  sa.Column("current_session_id", sa.Integer(), nullable=True))
    op.add_column("message_record",
                  sa.Column("session_id", sa.Integer(), nullable=True, index=True))

    # -- 数据迁移 ---------------------------------------------------------
    conn = op.get_bind()
    from config import Settings
    work_root = Settings().db_path.parent / "work"
    rows = conn.execute(sa.text(
        "SELECT project_id, session_id FROM project_session")).fetchall()
    for pid, sid in rows:
        csid = conn.execute(sa.text(
            "INSERT INTO chat_session (project_id,title,cc_session_id,"
            "created_at,updated_at) VALUES (:p,'历史会话',:s,CURRENT_TIMESTAMP,"
            "CURRENT_TIMESTAMP) RETURNING id"), {"p": pid, "s": sid}).scalar()
        conn.execute(sa.text(
            "UPDATE project SET current_session_id=:c WHERE id=:p"),
            {"c": csid, "p": pid})
    for (pid, cwd) in conn.execute(sa.text("SELECT id,cwd FROM project")).fetchall():
        if not cwd or not Path_isabs(cwd):
            fixed = work_root / f"p{pid}"
            fixed.mkdir(parents=True, exist_ok=True)
            conn.execute(sa.text("UPDATE project SET cwd=:c WHERE id=:p"),
                         {"c": str(fixed), "p": pid})
    seeds: list[tuple[str, bool, bool]] = []
    seen: set[str] = set()  # alias 唯一约束:env 双值同值时第二条跳过,免撞 UNIQUE
    import os
    if os.environ.get("WXROT_VISION_MODEL", "").strip():
        v = os.environ["WXROT_VISION_MODEL"].strip()
        seeds.append((v, False, True))
        seen.add(v)
    cm = os.environ.get("WXROT_CLAUDE_MODEL", "").strip()
    if cm and cm not in seen:  # 同值时简单跳过(保留 vision 种子标记),不回补另一标记
        seeds.append((cm, True, False))
    for alias, is_default, is_vision in seeds:
        conn.execute(sa.text(
            "INSERT INTO model_config (alias,litellm_model,is_default,is_vision,"
            "enabled,remark,created_at,updated_at) VALUES (:a,:m,:d,:v,0,"
            "'env 迁移种子',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"),
            {"a": alias, "m": f"openai/{alias}", "d": is_default, "v": is_vision})
    op.drop_table("project_session")
    op.execute(sa.text("DROP TABLE IF EXISTS conversation"))
    op.execute(sa.text("DROP TABLE IF EXISTS user_pack"))


def Path_isabs(p: str) -> bool:
    return p.startswith("/")


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS model_config"))
    op.create_table(
        "project_session",
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("project.id"),
                  primary_key=True),
        sa.Column("session_id", sa.String(128), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.drop_index("ix_message_record_session_id", table_name="message_record")
    op.drop_column("message_record", "session_id")
    op.drop_column("project", "current_session_id")
    op.drop_table("chat_session")
