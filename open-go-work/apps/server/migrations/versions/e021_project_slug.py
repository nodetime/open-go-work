"""e021:项目双名——slug(英文标识,必填唯一)+ name(显示名,可中文)。

用户新建项目表单改造(2026-12-10):英文名必填做标识,中文名可选
(≤30 字符)做显示;中文名缺省 = "pro-" + 英文名。sender 同步转可选
(多租户 P0:微信只是 IM 通道子域的回信地址)。

存量回填:name 本身是合法 slug 的沿用(如 e2e-check);中文/其他
(如「默认」)用 p-{id} 占位——显示名不动,树/会话零变化。

Revision ID: e021
Revises: e020
Create Date: 2026-12-10
"""
import re

import sqlalchemy as sa
from alembic import op

revision: str = "e021"
down_revision: str | None = "e020"
branch_labels: str | None = None
depends_on: str | None = None

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if not insp.has_table("project"):
        return
    cols = {c["name"] for c in insp.get_columns("project")}
    if "slug" not in cols:
        with op.batch_alter_table("project") as b:
            b.add_column(sa.Column("slug", sa.String(48), nullable=True))
    # 回填:合法英文 name 沿用,其余 p-{id};撞名(理论不可能,防御)加后缀
    from sqlalchemy import text

    rows = bind.execute(text("SELECT id, name FROM project")).fetchall()
    used: set[str] = set()
    for pid, name in rows:
        base = name if _SLUG_RE.match(name or "") else f"p-{pid}"
        slug, i = base, 2
        while slug in used:
            slug, i = f"{base}-{i}", i + 1
        used.add(slug)
        bind.execute(text("UPDATE project SET slug=:s WHERE id=:i"), {"s": slug, "i": pid})
    with op.batch_alter_table("project") as b:
        b.alter_column("slug", existing_type=sa.String(48), nullable=False)
        b.create_index("uq_project_slug", ["slug"], unique=True)


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if not insp.has_table("project"):
        return
    idxs = {i["name"] for i in insp.get_indexes("project")}
    with op.batch_alter_table("project") as b:
        if "uq_project_slug" in idxs:
            b.drop_index("uq_project_slug")
        b.drop_column("slug")
