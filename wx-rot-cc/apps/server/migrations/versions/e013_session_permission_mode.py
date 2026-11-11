"""chat_session 加 permission_mode 列:会话三模式(auto/plan/全放权)。

存量回填 NULL(= auto,跟随全局 defaultMode)——零迁移心智,清列即回滚。
设计:docs/specs/2026-11-11-session-modes-design.md。

Revision ID: e013
Revises: e012
Create Date: 2026-11-11
"""

import sqlalchemy as sa
from alembic import op

revision: str = "e013"
down_revision: str | None = "e012"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column("chat_session",
                  sa.Column("permission_mode", sa.String(16), nullable=True))


def downgrade() -> None:
    op.drop_column("chat_session", "permission_mode")
