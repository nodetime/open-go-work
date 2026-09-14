"""订阅推送:contact 加 context_token + subscription / app_setting 表。

Revision ID: e003
Revises: e002
Create Date: 2026-09-14
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e003"
down_revision: str | None = "e002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "contact",
        sa.Column("context_token", sa.String(256), nullable=False, server_default=""),
    )
    op.create_table(
        "subscription",
        sa.Column("code", sa.String(8), primary_key=True),
        sa.Column("sender", sa.String(64), nullable=True),
        sa.Column("display_name", sa.String(64), nullable=False, server_default=""),
        sa.Column("state", sa.String(8), nullable=False, server_default="pending"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("bound_at", sa.DateTime(), nullable=True),
    )
    op.create_table(
        "app_setting",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("value", sa.Text(), nullable=False, server_default=""),
    )


def downgrade() -> None:
    op.drop_table("app_setting")
    op.drop_table("subscription")
    op.drop_column("contact", "context_token")
