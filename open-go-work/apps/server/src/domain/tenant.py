"""多租户域形状(P0 基座,2026-12-10 方案 docs/multitenant-platform-design.md)。

业界共识形态:user(人)是一等实体,tenant/org 是容器(计费与权益单位),
membership 是带角色的关联;identities 平级可选——微信只是 IM 通道子域的
一个 provider,不配拥有特殊位(sender 降级为可选回信地址)。

计划(plan)= 每 plan 一组限额数值;租户可内联覆盖(null=用 plan 默认)。
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass, field

# 身份提供者:全部平级、全部可选(local=平台自己的账号密码)
PROVIDERS = ("local", "wechat", "wework", "feishu", "dingtalk")

# 角色三档(Sentry/Vercel 共识;billing 并入 owner)
ROLES = ("owner", "admin", "member")

# 平台管理员特别账号(is_superadmin):平台级角色,凌驾全部租户,
# 拥有全部功能(登录管理台/管租户/重置密码);与租户内 role 无关。
# 成员密码重置的默认值(管理台便捷操作,业界惯例:弱默认+引导尽快改密)。
RESET_PASSWORD = "123456"


@dataclass(frozen=True)
class Plan:
    """订阅计划:限额的默认出处。monthly_token_quota 单位=万 token。"""

    id: int
    name: str
    price_monthly: int
    max_members: int
    max_projects: int
    max_concurrent_turns: int
    monthly_token_quota: int


@dataclass(frozen=True)
class User:
    id: int
    username: str
    display_name: str
    is_superadmin: bool
    password_hash: str = ""  # 读取路径不带(out/me 不回);空=占位


@dataclass(frozen=True)
class Identity:
    id: int
    user_id: int
    provider: str
    provider_uid: str


@dataclass(frozen=True)
class Tenant:
    id: int
    name: str
    slug: str
    plan_id: int | None
    owner_user_id: int
    is_personal: bool
    enabled: bool
    # 限额覆盖:null=沿用 plan 默认(平台管理员手工覆盖,私有化常见诉求)
    ovr_max_members: int | None = None
    ovr_max_projects: int | None = None
    ovr_max_concurrent_turns: int | None = None
    ovr_monthly_tokens: int | None = None


@dataclass(frozen=True)
class Membership:
    id: int
    tenant_id: int
    user_id: int
    role: str


@dataclass(frozen=True)
class MemberView:
    """管理台成员行(user+identity 汇总,一次查询拼好)。
    is_superadmin=平台管理员特别账号(拥有全部功能,与租户内角色无关)。"""

    user_id: int
    username: str
    display_name: str
    role: str
    is_superadmin: bool = False
    providers: tuple[str, ...] = field(default_factory=tuple)


# ---------------------------------------------------------------- 密码

def hash_password(password: str) -> str:
    """scrypt(stdlib,零新依赖):存「scrypt$n$r$p$salt$hash」十六进制。

    n=2^14/r=8/p=1 是 OWASP 对 scrypt 的常见档位,毫秒级,登录低频可接受。
    """
    salt = secrets.token_bytes(16)
    n, r, p = 2**14, 8, 1
    digest = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=32)
    return f"scrypt${n}${r}${p}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    """常数时间比对(同 admin key 的时序侧信道纪律)。坏格式一律 False。"""
    try:
        algo, n, r, p, salt_hex, hash_hex = stored.split("$")
        if algo != "scrypt":
            return False
        digest = hashlib.scrypt(
            password.encode(), salt=bytes.fromhex(salt_hex),
            n=int(n), r=int(r), p=int(p), dklen=len(hash_hex) // 2)
        return hmac.compare_digest(digest.hex(), hash_hex)
    except (ValueError, TypeError):
        return False


def slugify(name: str) -> str:
    """租户 slug:小写字母数字与连字符(中文按音译外的兜底策略=剔除,
    空则用 tenant-<随机>)。管理台手改优先,这里只做默认生成。"""
    import re

    s = re.sub(r"[^a-z0-9-]+", "-", name.lower()).strip("-")
    return s or f"tenant-{secrets.token_hex(3)}"
