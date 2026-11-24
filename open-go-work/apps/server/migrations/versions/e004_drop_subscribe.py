"""订阅模块回滚:drop subscription / app_setting(contact.context_token 保留)。

Revision ID: e004
Revises: e003
Create Date: 2026-09-14
"""
from collections.abc import Sequence

from alembic import op

revision: str = "e004"
down_revision: str | None = "e003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_table("app_setting")
    op.drop_table("subscription")


def downgrade() -> None:
    raise NotImplementedError("订阅模块已整体移除,不回补表")
