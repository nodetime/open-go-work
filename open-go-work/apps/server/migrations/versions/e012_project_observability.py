"""e012:project 加观测两列(项目级 Langfuse 开关)。

langfuse_project_id 锚定 Langfuse 侧项目(改名不变);observability_enabled
控制项目 .claude/settings.json 的观测 env 段写入与否。
"""

import sqlalchemy as sa
from alembic import op

revision: str = "e012"
down_revision: str | None = "e011"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    with op.batch_alter_table("project") as t:
        t.add_column(sa.Column("langfuse_project_id", sa.String(64), nullable=True))
        t.add_column(sa.Column("observability_enabled", sa.Integer,
                               nullable=False, server_default="0"))


def downgrade() -> None:
    with op.batch_alter_table("project") as t:
        t.drop_column("observability_enabled")
        t.drop_column("langfuse_project_id")
