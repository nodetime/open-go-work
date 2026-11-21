"""port_registry 平台级端口登记表(ADR-013):4700-4799 全局仲裁真源。

port 全局唯一 = 仲裁依据;released 行留档可覆写(审计可溯)。
项目级 sites/site.db 不走 Alembic(每项目 create_all 自建)。

Revision ID: e014
Revises: e013
Create Date: 2026-11-21
"""

import sqlalchemy as sa
from alembic import op

revision: str = "e014"
down_revision: str | None = "e013"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "port_registry",
        sa.Column("port", sa.Integer(), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("site_name", sa.String(length=64), nullable=False),
        sa.Column("bind_ip", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("registered_at", sa.DateTime(), nullable=True),
        sa.Column("last_probe_at", sa.DateTime(), nullable=True),
        sa.Column("probe_ok", sa.Boolean(), nullable=True),
        sa.PrimaryKeyConstraint("port"),
    )
    op.create_index("ix_port_registry_project_id", "port_registry", ["project_id"])


def downgrade() -> None:
    op.drop_index("ix_port_registry_project_id", table_name="port_registry")
    op.drop_table("port_registry")
