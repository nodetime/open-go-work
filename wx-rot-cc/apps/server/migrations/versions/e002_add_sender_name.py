"""message_record 加 sender_name(消息流水带微信备注名)。

Revision ID: e002
Revises: e001
Create Date: 2026-09-14
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e002"
down_revision: str | None = "e001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "message_record",
        sa.Column("sender_name", sa.String(64), nullable=False, server_default=""),
    )


def downgrade() -> None:
    op.drop_column("message_record", "sender_name")
