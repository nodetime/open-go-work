"""baseline:截至 2026-09-14 的全部表(message_record 尚无 sender_name 列)。

Revision ID: e001
Revises:
Create Date: 2026-09-14
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "message_record",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("direction", sa.String(4), nullable=False),
        sa.Column("sender", sa.String(64), nullable=False),
        sa.Column("text", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(16), nullable=False, server_default=""),
        sa.Column("duration_sec", sa.Float(), nullable=False, server_default="0"),
        sa.Column("detail", sa.String(200), nullable=False, server_default=""),
        sa.Column("in_reply_to", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_message_record_created", "message_record", ["created_at"])
    op.create_index("ix_message_record_sender", "message_record", ["sender"])
    op.create_index("ix_message_record_status", "message_record", ["status"])

    op.create_table(
        "conversation",
        sa.Column("sender", sa.String(64), nullable=False),
        sa.Column("session_id", sa.String(128), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("sender"),
    )

    op.create_table(
        "contact",
        sa.Column("sender", sa.String(64), nullable=False),
        sa.Column("display_name", sa.String(64), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("sender"),
    )


def downgrade() -> None:
    op.drop_table("contact")
    op.drop_table("conversation")
    op.drop_index("ix_message_record_status", table_name="message_record")
    op.drop_index("ix_message_record_sender", table_name="message_record")
    op.drop_index("ix_message_record_created", table_name="message_record")
    op.drop_table("message_record")
