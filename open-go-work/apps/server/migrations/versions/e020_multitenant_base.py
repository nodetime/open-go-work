"""e020:多租户基座(P0)——账号/租户/成员/计划/会话六表 + project 归属换血。

docs/multitenant-platform-design.md:
- user(人)是一等实体;微信只是 IM 通道子域的一个 provider,不配特殊位
- 项目归属从 sender(微信 wxid)换成 tenant_id + owner_user_id;
  sender 列转 nullable(schema 语义先行,现有代码路径照填,行为零变化)
- 数据迁移:每个 distinct project.sender → user + identity(wechat)
  + 个人租户(owner);project 回填 tenant_id;播种三个 plan
- settings.admin_user/admin_password → 第一个 superadmin(绑定管理员微信
  所在的 user,本地密码与微信身份挂同一个人)

Revision ID: e020
Revises: e019
Create Date: 2026-12-10
"""
import sqlalchemy as sa
from alembic import op

revision: str = "e020"
down_revision: str | None = "e019"
branch_labels: str | None = None
depends_on: str | None = None

_PLANS = [
    # monthly_token_quota 单位=万 token(与用量页口径一致);播种实现在
    # infrastructure.tenant_store.seed_multitenant_legacy(ORM,幂等可单测)
    dict(name="free", price_monthly=0, max_members=2, max_projects=1,
         max_concurrent_turns=1, monthly_token_quota=2000),
    dict(name="pro", price_monthly=199, max_members=10, max_projects=10,
         max_concurrent_turns=3, monthly_token_quota=300000),
    dict(name="ent", price_monthly=0, max_members=99, max_projects=99,
         max_concurrent_turns=5, monthly_token_quota=250000),
]


_NEW_TABLES = ["user_session", "membership", "tenant", "plan",
               "user_identity", "users"]  # 删除逆序(FK 依赖)


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)

    # ---- 新表(create_all 兼容:已存在则跳过) --------------------------
    if not insp.has_table("users"):
        op.create_table(
            "users",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("username", sa.String(64), nullable=False, unique=True),
            sa.Column("password_hash", sa.String(256), nullable=False, server_default=""),
            sa.Column("display_name", sa.String(64), nullable=False, server_default=""),
            sa.Column("is_superadmin", sa.Integer, nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime, nullable=False),
        )
    if not insp.has_table("user_identity"):
        op.create_table(
            "user_identity",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("user_id", sa.Integer,
                      sa.ForeignKey("users.id"), nullable=False, index=True),
            sa.Column("provider", sa.String(16), nullable=False),
            sa.Column("provider_uid", sa.String(128), nullable=False),
            sa.UniqueConstraint("provider", "provider_uid", name="uq_identity"),
        )
    if not insp.has_table("plan"):
        op.create_table(
            "plan",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("name", sa.String(32), nullable=False, unique=True),
            sa.Column("price_monthly", sa.Integer, nullable=False, server_default="0"),
            sa.Column("max_members", sa.Integer, nullable=False, server_default="2"),
            sa.Column("max_projects", sa.Integer, nullable=False, server_default="1"),
            sa.Column("max_concurrent_turns", sa.Integer, nullable=False, server_default="1"),
            sa.Column("monthly_token_quota", sa.Integer, nullable=False, server_default="2000"),
        )
    if not insp.has_table("tenant"):
        op.create_table(
            "tenant",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("name", sa.String(64), nullable=False),
            sa.Column("slug", sa.String(48), nullable=False, unique=True),
            sa.Column("plan_id", sa.Integer, sa.ForeignKey("plan.id"), nullable=False),
            sa.Column("owner_user_id", sa.Integer,
                      sa.ForeignKey("users.id"), nullable=False),
            sa.Column("is_personal", sa.Integer, nullable=False, server_default="0"),
            sa.Column("enabled", sa.Integer, nullable=False, server_default="1"),
            sa.Column("ovr_max_members", sa.Integer, nullable=True),
            sa.Column("ovr_max_projects", sa.Integer, nullable=True),
            sa.Column("ovr_max_concurrent_turns", sa.Integer, nullable=True),
            sa.Column("ovr_monthly_tokens", sa.Integer, nullable=True),
            sa.Column("created_at", sa.DateTime, nullable=False),
        )
    if not insp.has_table("membership"):
        op.create_table(
            "membership",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("tenant_id", sa.Integer,
                      sa.ForeignKey("tenant.id"), nullable=False, index=True),
            sa.Column("user_id", sa.Integer,
                      sa.ForeignKey("users.id"), nullable=False, index=True),
            sa.Column("role", sa.String(16), nullable=False, server_default="member"),
            sa.UniqueConstraint("tenant_id", "user_id", name="uq_member"),
        )
    if not insp.has_table("user_session"):
        op.create_table(
            "user_session",
            sa.Column("token", sa.String(64), primary_key=True),
            sa.Column("user_id", sa.Integer,
                      sa.ForeignKey("users.id"), nullable=False, index=True),
            sa.Column("created_at", sa.DateTime, nullable=False),
            sa.Column("expires_at", sa.DateTime, nullable=False),
        )

    # ---- project 归属换血(空库守卫:纯迁移链养的库没有 project 表) ----
    if not insp.has_table("project"):
        return
    cols = {c["name"] for c in insp.get_columns("project")}
    with op.batch_alter_table("project") as b:
        if "tenant_id" not in cols:
            b.add_column(sa.Column("tenant_id", sa.Integer, nullable=True))
        if "owner_user_id" not in cols:
            b.add_column(sa.Column("owner_user_id", sa.Integer, nullable=True))
        # sender:微信回信地址(可选)——schema 降级,行为不变(现有路径照填)
        b.alter_column("sender", existing_type=sa.String(64), nullable=True)
    # ORM 声明了 ix_project_tenant_id;从 e019 迁上来的库补上,与全新库一致
    if "ix_project_tenant_id" not in {i["name"] for i in sa.inspect(bind).get_indexes("project")}:
        op.create_index("ix_project_tenant_id", "project", ["tenant_id"])

    # ---- 数据迁移(ORM 实现,类型适配/幂等/可单测) -----------------------
    from infrastructure.tenant_store import seed_multitenant_legacy

    seed_multitenant_legacy(bind)
    # 评审 #5:plan NOT NULL(执法无第三态)。seed 后所有 tenant 已挂
    # free/显式 plan,此处收紧;重跑(create_all 建的列已非空)时跳过
    cols_t = [c for c in sa.inspect(bind).get_columns("tenant")
              if c["name"] == "plan_id"]
    if cols_t and cols_t[0]["nullable"]:
        with op.batch_alter_table("tenant") as b:
            b.alter_column("plan_id", existing_type=sa.Integer, nullable=False)


def downgrade() -> None:
    bind = op.get_bind()
    # 旧结构 sender NOT NULL 且与 name 联合唯一:Web 新建的无 sender 项目给每行唯一占位
    bind.execute(sa.text("UPDATE project SET sender = 'web-' || id WHERE sender IS NULL"))
    # 先删索引再删列:SQLite 重建表时索引引用的列不存在会直接失败
    if "ix_project_tenant_id" in {i["name"] for i in sa.inspect(bind).get_indexes("project")}:
        op.drop_index("ix_project_tenant_id", table_name="project")
    with op.batch_alter_table("project") as b:
        cols = {c["name"] for c in sa.inspect(bind).get_columns("project")}
        if "tenant_id" in cols:
            b.drop_column("tenant_id")
        if "owner_user_id" in cols:
            b.drop_column("owner_user_id")
        b.alter_column("sender", existing_type=sa.String(64), nullable=False)
    for t in _NEW_TABLES:
        if sa.inspect(bind).has_table(t):
            op.drop_table(t)
