"""e018:model_config 加 context_window 列(模型上下文窗口,可界面编辑)。

水位环分母自此两层取值:模型登记(设置页改)> 模型名映射兜底。
用户实情 2026-12-05:全系 glm-5.3+ 百万窗口,映射默认同步改 1M。

Revision ID: e018
Revises: e017
Create Date: 2026-12-05
"""

import sqlalchemy as sa
from alembic import op

revision: str = "e018"
down_revision: str | None = "e017"
branch_labels: str | None = None
depends_on: str | None = None

_TABLE = "model_config"


def upgrade() -> None:
    # 幂等守卫(与 e016/e017 同款):lifespan create_all 建表含新列时跳过
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns(_TABLE)}
    if "context_window" in cols:
        return
    op.add_column(_TABLE, sa.Column("context_window", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column(_TABLE, "context_window")
