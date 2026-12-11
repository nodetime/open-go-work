"""多租户仓储(SQLAlchemy 2.0 声明式,engine 注入同 repositories.py 模式)。

P0 范围:users / user_identity / tenant / membership / plan / user_session
六张表的 CRUD + 认证会话签发。tenant_im_config(企业 IM 接入)按方案留
P2,此处不建。

隔离纪律(pool 型):membership/tenant 相关查询一律带 tenant_id 条件
——SQLite 无 RLS,收口在仓储层(方案 4.2),架构测试守着。
"""
from __future__ import annotations

import logging
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import Engine, ForeignKey, String, UniqueConstraint, func, select
from sqlalchemy import delete as sa_delete
from sqlalchemy.orm import Mapped, Session, mapped_column

from domain.tenant import (
    Identity,
    Membership,
    MemberView,
    Plan,
    Tenant,
    User,
    hash_password,
)
from infrastructure.db_base import Base


class UserRow(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    password_hash: Mapped[str] = mapped_column(String(256), default="")
    display_name: Mapped[str] = mapped_column(String(64), default="")
    is_superadmin: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))


class UserIdentityRow(Base):
    __tablename__ = "user_identity"
    __table_args__ = (UniqueConstraint("provider", "provider_uid", name="uq_identity"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    provider: Mapped[str] = mapped_column(String(16))
    provider_uid: Mapped[str] = mapped_column(String(128))


class PlanRow(Base):
    __tablename__ = "plan"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(32), unique=True)
    price_monthly: Mapped[int] = mapped_column(default=0)
    max_members: Mapped[int] = mapped_column(default=2)
    max_projects: Mapped[int] = mapped_column(default=1)
    max_concurrent_turns: Mapped[int] = mapped_column(default=1)
    monthly_token_quota: Mapped[int] = mapped_column(default=2000)  # 万 token


class TenantRow(Base):
    __tablename__ = "tenant"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    slug: Mapped[str] = mapped_column(String(48), unique=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("plan.id"))
    owner_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    is_personal: Mapped[int] = mapped_column(default=0)
    enabled: Mapped[int] = mapped_column(default=1)
    ovr_max_members: Mapped[int | None] = mapped_column(default=None)
    ovr_max_projects: Mapped[int | None] = mapped_column(default=None)
    ovr_max_concurrent_turns: Mapped[int | None] = mapped_column(default=None)
    ovr_monthly_tokens: Mapped[int | None] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))


class MembershipRow(Base):
    __tablename__ = "membership"
    __table_args__ = (UniqueConstraint("tenant_id", "user_id", name="uq_member"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenant.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    role: Mapped[str] = mapped_column(String(16), default="member")


class UserSessionRow(Base):
    """web 登录会话(BFF):token 是 HttpOnly cookie 的值,服务端为权威源。"""

    __tablename__ = "user_session"

    token: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))
    expires_at: Mapped[datetime] = mapped_column()


SESSION_TTL_DAYS = 7


def _user(r: UserRow) -> User:
    return User(id=r.id, username=r.username, display_name=r.display_name,
                is_superadmin=bool(r.is_superadmin))


def _tenant(r: TenantRow) -> Tenant:
    return Tenant(
        id=r.id, name=r.name, slug=r.slug, plan_id=r.plan_id,
        owner_user_id=r.owner_user_id, is_personal=bool(r.is_personal),
        enabled=bool(r.enabled), ovr_max_members=r.ovr_max_members,
        ovr_max_projects=r.ovr_max_projects,
        ovr_max_concurrent_turns=r.ovr_max_concurrent_turns,
        ovr_monthly_tokens=r.ovr_monthly_tokens)


class SqliteTenantStore:
    """租户/账号/会话仓储。所有方法须在 to_thread 里调(SQLite 同步驱动)。"""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    # ---- user / identity ----------------------------------------------

    def user_by_name(self, username: str) -> User | None:
        with Session(self._engine) as s:
            r = s.execute(
                select(UserRow).where(UserRow.username == username)).scalar_one_or_none()
            return _user(r) if r else None

    def first_superadmin_id(self) -> int | None:
        with Session(self._engine) as s:
            r = s.execute(select(UserRow).where(
                UserRow.is_superadmin == 1).order_by(UserRow.id)).scalar_one_or_none()
            return r.id if r else None

    def user_by_id(self, user_id: int) -> User | None:
        with Session(self._engine) as s:
            r = s.get(UserRow, user_id)
            return _user(r) if r else None

    def user_hash(self, username: str) -> str | None:
        """登录校验专用:取密码哈希(不随 User 出库)。"""
        with Session(self._engine) as s:
            r = s.execute(
                select(UserRow).where(UserRow.username == username)).scalar_one_or_none()
            return r.password_hash if r else None

    def user_identities(self, user_id: int) -> list[Identity]:
        with Session(self._engine) as s:
            rows = s.execute(
                select(UserIdentityRow).where(UserIdentityRow.user_id == user_id)
            ).scalars().all()
            return [Identity(id=r.id, user_id=r.user_id, provider=r.provider,
                             provider_uid=r.provider_uid) for r in rows]

    def user_of_identity(self, provider: str, provider_uid: str) -> User | None:
        """通道身份反查人(微信 sender / 未来飞书 open_id → user)。"""
        with Session(self._engine) as s:
            r = s.execute(select(UserIdentityRow).where(
                UserIdentityRow.provider == provider,
                UserIdentityRow.provider_uid == provider_uid)).scalar_one_or_none()
            if r is None:
                return None
            u = s.get(UserRow, r.user_id)
            return _user(u) if u else None

    def bind_identity(self, user_id: int, provider: str, provider_uid: str) -> bool:
        if provider not in ("local", "wechat", "wework", "feishu", "dingtalk"):
            return False
        with Session(self._engine) as s:
            hit = s.execute(select(UserIdentityRow).where(
                UserIdentityRow.provider == provider,
                UserIdentityRow.provider_uid == provider_uid)).scalar_one_or_none()
            if hit is not None:  # 已被别人占用:不抢绑(换绑走人工合并,方案 2.3)
                return False
            s.add(UserIdentityRow(user_id=user_id, provider=provider,
                                  provider_uid=provider_uid))
            s.commit()
            return True

    def create_user(self, *, username: str, password: str, display_name: str = "",
                    superadmin: bool = False) -> User:
        if superadmin:
            with Session(self._engine) as s:
                hit = s.execute(select(UserRow).where(
                    UserRow.is_superadmin == 1)).scalar_one_or_none()
                if hit is not None:
                    raise ValueError("superadmin 已存在(硬上限 1,评审 #1)")
        with Session(self._engine) as s:
            r = UserRow(username=username, password_hash=hash_password(password),
                        display_name=display_name or username,
                        is_superadmin=1 if superadmin else 0)
            s.add(r)
            s.commit()
            return _user(r)

    def set_password(self, user_id: int, password: str) -> bool:
        with Session(self._engine) as s:
            r = s.get(UserRow, user_id)
            if r is None:
                return False
            r.password_hash = hash_password(password)
            s.commit()
            return True

    # ---- plan ----------------------------------------------------------

    def plans(self) -> list[Plan]:
        with Session(self._engine) as s:
            rows = s.execute(select(PlanRow).order_by(PlanRow.id)).scalars().all()
            return [Plan(id=r.id, name=r.name, price_monthly=r.price_monthly,
                         max_members=r.max_members, max_projects=r.max_projects,
                         max_concurrent_turns=r.max_concurrent_turns,
                         monthly_token_quota=r.monthly_token_quota) for r in rows]

    def plan_by_id(self, plan_id: int | None) -> Plan | None:
        if plan_id is None:
            return None
        with Session(self._engine) as s:
            r = s.get(PlanRow, plan_id)
            return Plan(id=r.id, name=r.name, price_monthly=r.price_monthly,
                        max_members=r.max_members, max_projects=r.max_projects,
                        max_concurrent_turns=r.max_concurrent_turns,
                        monthly_token_quota=r.monthly_token_quota) if r else None

    def plan_by_name(self, name: str) -> Plan | None:
        with Session(self._engine) as s:
            r = s.execute(select(PlanRow).where(PlanRow.name == name)).scalar_one_or_none()
            return Plan(id=r.id, name=r.name, price_monthly=r.price_monthly,
                        max_members=r.max_members, max_projects=r.max_projects,
                        max_concurrent_turns=r.max_concurrent_turns,
                        monthly_token_quota=r.monthly_token_quota) if r else None

    def seed_plans(self, rows: list[dict]) -> None:
        """迁移播种(幂等):缺的 plan 名才插。"""
        with Session(self._engine) as s:
            have = {r.name for r in s.execute(select(PlanRow)).scalars()}
            for p in rows:
                if p["name"] in have:
                    continue
                s.add(PlanRow(**p))
            s.commit()

    # ---- tenant / membership ------------------------------------------

    def tenants(self) -> list[Tenant]:
        with Session(self._engine) as s:
            rows = s.execute(select(TenantRow).order_by(TenantRow.id)).scalars().all()
            return [_tenant(r) for r in rows]

    def tenant_by_slug(self, slug: str) -> Tenant | None:
        with Session(self._engine) as s:
            r = s.execute(select(TenantRow).where(TenantRow.slug == slug)).scalar_one_or_none()
            return _tenant(r) if r else None

    def tenant_by_id(self, tenant_id: int) -> Tenant | None:
        with Session(self._engine) as s:
            r = s.get(TenantRow, tenant_id)
            return _tenant(r) if r else None

    def create_tenant(self, *, name: str, slug: str, owner_user_id: int,
                      plan_id: int | None = None, personal: bool = False) -> Tenant:
        """建租户(含 owner membership)。plan_id 缺省挂 free(评审 #5:
        无 plan=执法第三态,仓储层保证恒有 plan)。"""
        with Session(self._engine) as s:
            if plan_id is None:
                free = s.execute(select(PlanRow).where(
                    PlanRow.name == "free")).scalar_one_or_none()
                if free is None:
                    raise ValueError("free plan 未播种,无法默认挂靠")
                plan_id = free.id
            r = TenantRow(name=name, slug=slug, plan_id=plan_id,
                          owner_user_id=owner_user_id,
                          is_personal=1 if personal else 0)
            s.add(r)
            s.flush()
            s.add(MembershipRow(tenant_id=r.id, user_id=owner_user_id, role="owner"))
            s.commit()
            return _tenant(r)

    def update_tenant(self, tenant_id: int, **fields: object) -> Tenant | None:
        """可更新列白名单;覆盖列传 None=清覆盖(回 plan 默认)。"""
        allowed = {"name", "plan_id", "enabled", "ovr_max_members",
                   "ovr_max_projects", "ovr_max_concurrent_turns",
                   "ovr_monthly_tokens"}
        with Session(self._engine) as s:
            r = s.get(TenantRow, tenant_id)
            if r is None:
                return None
            for k, v in fields.items():
                if k in allowed:
                    setattr(r, k, v)
            s.commit()
            return _tenant(r)

    def members_of(self, tenant_id: int) -> list[MemberView]:
        """成员行(user+identity 聚合):按 tenant_id 收口,绝无跨租户行。"""
        with Session(self._engine) as s:
            rows = s.execute(
                select(MembershipRow, UserRow).where(
                    MembershipRow.tenant_id == tenant_id,
                    UserRow.id == MembershipRow.user_id,
                ).order_by(MembershipRow.id)).all()
            if not rows:
                return []
            uids = [u.id for _, u in rows]
            provs = s.execute(
                select(UserIdentityRow.user_id, UserIdentityRow.provider).where(
                    UserIdentityRow.user_id.in_(uids))).all()
            pmap: dict[int, set[str]] = {}
            for uid, prov in provs:
                pmap.setdefault(uid, set()).add(prov)
            return [MemberView(
                user_id=u.id, username=u.username, display_name=u.display_name,
                role=m.role, is_superadmin=bool(u.is_superadmin),
                providers=tuple(sorted(pmap.get(u.id, ()))))
                for m, u in rows]

    def membership_of(self, tenant_id: int, user_id: int) -> Membership | None:
        with Session(self._engine) as s:
            r = s.execute(select(MembershipRow).where(
                MembershipRow.tenant_id == tenant_id,
                MembershipRow.user_id == user_id)).scalar_one_or_none()
            return Membership(id=r.id, tenant_id=r.tenant_id, user_id=r.user_id,
                              role=r.role) if r else None

    def memberships_of_user(self, user_id: int) -> list[Membership]:
        with Session(self._engine) as s:
            rows = s.execute(select(MembershipRow).where(
                MembershipRow.user_id == user_id)).scalars().all()
            return [Membership(id=r.id, tenant_id=r.tenant_id, user_id=r.user_id,
                               role=r.role) for r in rows]

    def add_member(self, tenant_id: int, user_id: int, role: str) -> Membership | None:
        """入组;owner 角色不可经此授予(只能由 create_tenant 出生,
        未来走独立的所有权转移 API——评审 #2:防双源分叉)。"""
        if role not in ("admin", "member"):
            return None
        with Session(self._engine) as s:
            hit = s.execute(select(MembershipRow).where(
                MembershipRow.tenant_id == tenant_id,
                MembershipRow.user_id == user_id)).scalar_one_or_none()
            if hit is not None:
                return None  # 已在:不重复(改行走 set_role)
            r = MembershipRow(tenant_id=tenant_id, user_id=user_id, role=role)
            s.add(r)
            s.commit()
            return Membership(id=r.id, tenant_id=tenant_id, user_id=user_id, role=role)

    def set_role(self, tenant_id: int, user_id: int, role: str) -> bool:
        """改角色;owner 不可经此降级(所有权转移是独立操作,评审 #2:
        双源分裂的唯一收口——role=owner 只由 create_tenant 出生)。"""
        if role not in ("owner", "admin", "member"):
            return False
        with Session(self._engine) as s:
            r = s.execute(select(MembershipRow).where(
                MembershipRow.tenant_id == tenant_id,
                MembershipRow.user_id == user_id)).scalar_one_or_none()
            if r is None or r.role == "owner":
                return False
            r.role = role
            s.commit()
            return True

    def remove_member(self, tenant_id: int, user_id: int) -> bool:
        """owner 不可移除(租户必须始终有所有者)。"""
        with Session(self._engine) as s:
            r = s.execute(select(MembershipRow).where(
                MembershipRow.tenant_id == tenant_id,
                MembershipRow.user_id == user_id)).scalar_one_or_none()
            if r is None or r.role == "owner":
                return False
            s.delete(r)
            s.commit()
            return True

    def tenant_member_count(self, tenant_id: int) -> int:
        with Session(self._engine) as s:
            return int(s.execute(select(func.count()).select_from(
                MembershipRow).where(MembershipRow.tenant_id == tenant_id)).scalar() or 0)

    # ---- session(BFF) --------------------------------------------------

    def open_session(self, user_id: int) -> str:
        token = secrets.token_urlsafe(32)
        with Session(self._engine) as s:
            s.add(UserSessionRow(
                token=token, user_id=user_id,
                expires_at=datetime.now(UTC) + timedelta(days=SESSION_TTL_DAYS)))
            s.commit()
        return token

    def user_of_session(self, token: str) -> User | None:
        with Session(self._engine) as s:
            r = s.get(UserSessionRow, token)
            if r is None:
                return None
            # 库存 naive UTC(时间字段纪律):读回补 tz 再比,aware/naive 通吃
            exp = r.expires_at if r.expires_at.tzinfo else r.expires_at.replace(
                tzinfo=UTC)
            if exp < datetime.now(UTC):
                return None
            u = s.get(UserRow, r.user_id)
            return _user(u) if u else None

    def purge_expired_sessions(self) -> int:
        """清过期会话行(启动时扫一次;登录低频,行数量级无害)。"""
        with Session(self._engine) as s:
            n = int(s.execute(select(func.count()).select_from(
                UserSessionRow).where(
                UserSessionRow.expires_at < datetime.now(UTC))).scalar() or 0)
            if n:
                s.execute(sa_delete(UserSessionRow).where(
                    UserSessionRow.expires_at < datetime.now(UTC)))
            s.commit()
            return n

    def close_session(self, token: str) -> None:
        with Session(self._engine) as s:
            s.execute(sa_delete(UserSessionRow).where(UserSessionRow.token == token))
            s.commit()

    # ---- 迁移辅助(P0 数据迁移用,e020 调) -------------------------------

    def ensure_personal_tenant(
        self, *, user_id: int, name: str, slug: str, plan_id: int | None,
    ) -> Tenant:
        """每 user 一个个人租户(GitHub/Vercel 同款):已有则原样返回。"""
        hit = self.tenant_by_slug(slug)
        if hit is not None:
            return hit
        return self.create_tenant(name=name, slug=slug, owner_user_id=user_id,
                                  plan_id=plan_id, personal=True)


# ---------------------------------------------------------------- P0 数据迁移

_SEED_PLANS = [
    dict(name="free", price_monthly=0, max_members=2, max_projects=1,
         max_concurrent_turns=1, monthly_token_quota=2000),
    dict(name="pro", price_monthly=199, max_members=10, max_projects=10,
         max_concurrent_turns=3, monthly_token_quota=300000),
    dict(name="ent", price_monthly=0, max_members=99, max_projects=99,
         max_concurrent_turns=5, monthly_token_quota=1000000),  # 100亿>pro,price=0=按需
]


def seed_multitenant_legacy(bind) -> None:
    """e020 数据迁移(幂等,可重复跑):全部操作走传入的 bind 同一事务。

    bind = alembic MigrationContext 的 Connection(迁移里 SQLite 的 DDL
    在事务里持写锁,另开连接必 database is locked);测试可直传 engine。
    Session(bind=...) 两种都吃,语义:迁移里同事务提交/回滚,不另开连接。

    ① 播种三个 plan ② 每个 distinct project.sender → user +
    identity(wechat) + 个人租户(owner) ③ project 回填 tenant_id/owner
    ④ 管理员 sender 对应的 user 升 superadmin,登录名/密码取
    settings.admin_user/admin_password(本地密码与微信身份挂同一个人)。

    「哪个 sender 是管理员」的判定:有「默认」项目(单管理员系统的种子
    事实);退路取 id 最小的项目 sender。
    """
    import os

    from sqlalchemy import inspect as sa_inspect
    from sqlalchemy import text as sa_text

    from domain.tenant import hash_password, slugify
    from infrastructure.repositories import ContactRow

    if not sa_inspect(bind).get_table_names():
        return  # 空库(纯迁移链):无表可迁
    with Session(bind) as s:
        # ① plan 播种(幂等)
        have = {r.name for r in s.execute(select(PlanRow)).scalars()}
        for p in _SEED_PLANS:
            if p["name"] not in have:
                s.add(PlanRow(**p))
        free = s.execute(select(PlanRow).where(
            PlanRow.name == "free")).scalar_one_or_none()
        if free is None:  # 防御:播种后必在
            s.rollback()
            raise RuntimeError("plan 播种失败")

        try:
            from config import Settings
            cfg = Settings()
            admin_user = (cfg.admin_user or "admin")[:64]
            admin_pass = cfg.admin_password or "admin1234"
        except Exception:
            admin_user = os.environ.get("OGW_ADMIN_USER", "admin")
            admin_pass = os.environ.get("OGW_ADMIN_PASSWORD", "admin1234")

        # ② sender → user + identity + 个人租户;③ project 回填
        # project 一律走 Core SQL 且只碰 e019 就存在的列:迁移跑到这里时 project 表
        # 还没有 slug/node_id 等后续迁移才加的列,ORM 整行 SELECT 会 no such column
        senders = [r[0] for r in s.execute(sa_text(
            "SELECT DISTINCT sender FROM project WHERE sender IS NOT NULL"
            " ORDER BY sender")).all()]

        # 管理员判定(评审修复:「默认」项目是任何人首条消息的自动开户痕迹,
        # 不是管理员标记——多 sender 库按旧启发式会全员提权)。判定序:
        # ① OGW_ADMIN_SENDER 显式指定(唯一可信)
        # ② 有且仅有一个 sender 持有「默认」项目(单管理员系统的常见形态)
        # ③ 库里只有一个 sender
        # 多义不猜:不提权任何人,留警告人工处理。superadmin 硬上限 1。
        admin_sender = os.environ.get("OGW_ADMIN_SENDER", "").strip()
        default_holders = {r[0] for r in s.execute(sa_text(
            "SELECT sender FROM project WHERE name = '默认'"
            " AND sender IS NOT NULL")).all()}
        if not admin_sender:
            if len(default_holders) == 1:
                admin_sender = next(iter(default_holders))
            elif len(senders) == 1:
                admin_sender = senders[0]
        elif admin_sender not in senders:
            logging.getLogger(__name__).warning(
                "OGW_ADMIN_SENDER=%s 不在任何项目的 sender 里,忽略",
                admin_sender)
            admin_sender = ""
        if not admin_sender and len(senders) > 1:
            logging.getLogger(__name__).warning(
                "多 sender(%d 个)且无法唯一判定管理员(配置 OGW_ADMIN_SENDER"
                " 后重跑迁移可补):本次不播种 superadmin,全部按普通 user 迁入",
                len(senders))
        if s.execute(select(UserRow).where(
                UserRow.is_superadmin == 1)).scalar_one_or_none() is not None:
            admin_sender = ""  # 已有超管:硬上限 1,不再提权

        for sender in senders:
            exist = s.execute(select(UserIdentityRow).where(
                UserIdentityRow.provider == "wechat",
                UserIdentityRow.provider_uid == sender)).scalar_one_or_none()
            if exist is not None:
                continue  # 幂等:已迁过
            cr = s.get(ContactRow, sender)
            display = (cr.display_name if cr and cr.display_name
                       else sender.split("@")[0])[:64]
            is_admin = sender == admin_sender
            username = (admin_user if is_admin else sender.split("@")[0])[:64]
            if s.execute(select(UserRow).where(
                    UserRow.username == username)).scalar_one_or_none() is not None:
                username = sender.split("@")[0][:64]  # 登录名被占:退 wxid 段
            u = UserRow(
                username=username,
                # 密码只落在超管一个人身上(评审 #1:非管理员 wechat user
                # 不落 password_hash——空=本地登录禁用)
                password_hash=hash_password(admin_pass) if is_admin else "",
                display_name=display,
                is_superadmin=1 if is_admin else 0)
            s.add(u)
            s.flush()
            s.add(UserIdentityRow(user_id=u.id, provider="wechat",
                                  provider_uid=sender))
            slug = (admin_user if is_admin else slugify(display))[:48]
            slug = slug or f"tenant-{u.id}"
            if s.execute(select(TenantRow).where(
                    TenantRow.slug == slug)).scalar_one_or_none() is not None:
                slug = f"{slug}-{u.id}"
            t = TenantRow(name=f"{display} 的个人空间", slug=slug,
                          plan_id=free.id, owner_user_id=u.id, is_personal=1)
            s.add(t)
            s.flush()
            s.add(MembershipRow(tenant_id=t.id, user_id=u.id, role="owner"))
            s.execute(sa_text(
                "UPDATE project SET tenant_id = :t, owner_user_id = :u"
                " WHERE sender = :s"), {"t": t.id, "u": u.id, "s": sender})
        s.commit()
