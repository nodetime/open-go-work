"""e026:项目归属补课——补租户索引,并回填没挂租户的项目。

线上 e021 库的真实遗留:
- 从 e019 迁上来的库没有 ix_project_tenant_id(ORM 声明了 index=True,全新库有)。
- 主干多租户上线后、归属解析接入前用旧路径新建的项目,tenant_id/owner_user_id 为空。
  按「project.sender -> 微信身份 -> 其个人租户」回填;对不上身份的项目保持原样,不乱挂。

幂等:索引存在则跳过;只回填 tenant_id 为空的行。

Revision ID: e026
Revises: e025
Create Date: 2026-12-11
"""

import sqlalchemy as sa
from alembic import op

revision: str = "e026"
down_revision: str | None = "e025"
branch_labels: str | None = None
depends_on: str | None = None

_OWNER_OF_SENDER = (
    "SELECT ui.user_id FROM user_identity ui JOIN tenant t ON t.owner_user_id = ui.user_id"
    " WHERE ui.provider = 'wechat' AND ui.provider_uid = project.sender AND t.is_personal = 1"
    " ORDER BY t.id LIMIT 1"
)
_TENANT_OF_SENDER = (
    "SELECT t.id FROM user_identity ui JOIN tenant t ON t.owner_user_id = ui.user_id"
    " WHERE ui.provider = 'wechat' AND ui.provider_uid = project.sender AND t.is_personal = 1"
    " ORDER BY t.id LIMIT 1"
)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("project"):
        return
    columns = {column["name"] for column in inspector.get_columns("project")}
    if "tenant_id" not in columns:
        return  # 主干 e020 尚未生效的库(不应出现);交给 e020 处理
    if "ix_project_tenant_id" not in {i["name"] for i in inspector.get_indexes("project")}:
        op.create_index("ix_project_tenant_id", "project", ["tenant_id"])
    if inspector.has_table("user_identity") and inspector.has_table("tenant"):
        bind.execute(sa.text(
            f"UPDATE project SET tenant_id = ({_TENANT_OF_SENDER}),"
            f" owner_user_id = ({_OWNER_OF_SENDER})"
            f" WHERE tenant_id IS NULL AND sender IS NOT NULL AND EXISTS ({_TENANT_OF_SENDER})"))


def downgrade() -> None:
    # 回填的是数据修复,无需撤销;索引由 e020 降级时按需删除
    pass
