"""技能包:skill_pack 目录表 + user_pack 开通关系表。

Revision ID: e005
Revises: e004
Create Date: 2026-09-15
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e005"
down_revision: str | None = "e004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "skill_pack",
        sa.Column("name", sa.String(32), primary_key=True),
        sa.Column("title", sa.String(64), nullable=False, server_default=""),
        sa.Column("alias", sa.String(32), nullable=False, server_default=""),
        sa.Column("keywords", sa.String(256), nullable=False, server_default=""),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "user_pack",
        sa.Column("sender", sa.String(64), primary_key=True),
        sa.Column("name", sa.String(32), primary_key=True),
        sa.Column("always_on", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("granted_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["name"], ["skill_pack.name"], ondelete="CASCADE"
        ),
    )


def downgrade() -> None:
    op.drop_table("user_pack")
    op.drop_table("skill_pack")
