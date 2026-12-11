"""租户域路由(P0 基座):session 认证 + 租户/成员/plan 管理 API。

docs/multitenant-platform-design.md §4.5/4.6:管理域走 /api/orgs/{slug};
鉴权双轨(require_admin:X-Admin-Key ∥ ogw_session superadmin)。
租户端成员视角与 IM 接入(tenant_im_config)按方案留 P2。
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from api.auth import SESSION_COOKIE, current_session_user
from api.auth import require_admin as _admin
from api.state import state
from domain.tenant import ROLES, slugify

router = APIRouter()


def _store(request: Request):
    store = getattr(request.app.state, "tenant_store", None)
    if store is None:
        raise HTTPException(503, "租户模块未注入")
    return store


# ---------------------------------------------------------------- session 认证

class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


@router.post("/api/auth/login")
async def auth_login(request: Request, body: LoginIn):
    """账号密码 → HttpOnly cookie 会话(BFF:P0 自建,零外部依赖)。

    校验失败不区分「用户不存在/密码错」(统一报错,不泄露账号枚举)。
    """
    from fastapi.responses import JSONResponse

    store = _store(request)
    h = await asyncio.to_thread(store.user_hash, body.username)
    from domain.tenant import verify_password

    if h is None or h == "" or not verify_password(body.password, h):
        raise HTTPException(401, "用户名或密码不正确")
    u = await asyncio.to_thread(store.user_by_name, body.username)
    assert u is not None
    token = await asyncio.to_thread(store.open_session, u.id)
    me = await asyncio.to_thread(_me_of, store, u.id)
    resp = JSONResponse(me)
    resp.set_cookie(
        SESSION_COOKIE, token, httponly=True, samesite="lax",
        path="/", max_age=7 * 24 * 3600)
    return resp


@router.post("/api/auth/logout")
async def auth_logout(request: Request, response: Response) -> dict:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        await asyncio.to_thread(_store(request).close_session, token)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True}


@router.get("/api/auth/me")
async def auth_me(request: Request) -> dict:
    """当前会话的人+租户清单(未登录 401)。P2 租户端切换的落点。"""
    u = current_session_user(request)
    if u is None:
        raise HTTPException(401, "未登录")
    return await asyncio.to_thread(_me_of, _store(request), u.id)


def _me_of(store, user_id: int) -> dict:
    u = store.user_by_id(user_id)
    if u is None:
        raise HTTPException(404, "用户不存在")
    return {
        "user": {"id": u.id, "username": u.username,
                 "display_name": u.display_name, "is_superadmin": u.is_superadmin},
        "memberships": [
            {"tenant_id": m.tenant_id, "role": m.role}
            for m in store.memberships_of_user(u.id)],
    }


# ---------------------------------------------------------------- plan

@router.get("/api/plans")
async def plans_list(request: Request) -> dict:
    _admin(request)
    return {"plans": [
        {"id": p.id, "name": p.name, "price_monthly": p.price_monthly,
         "max_members": p.max_members, "max_projects": p.max_projects,
         "max_concurrent_turns": p.max_concurrent_turns,
         "monthly_token_quota": p.monthly_token_quota}
        for p in await asyncio.to_thread(_store(request).plans)]}


# ---------------------------------------------------------------- 租户

class TenantIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    slug: str = Field(default="", max_length=48)
    plan_name: str = Field(default="")


@router.get("/api/orgs")
async def orgs_list(request: Request) -> dict:
    """租户列表(超管台):带成员/项目计数——一次读,SQLite 内聚合。"""
    _admin(request)
    store = _store(request)
    rows = await asyncio.to_thread(store.tenants)
    out = []
    for t in rows:
        members = await asyncio.to_thread(store.tenant_member_count, t.id)
        projects = await asyncio.to_thread(
            _project_count_of, request, t.id)
        out.append({
            "id": t.id, "name": t.name, "slug": t.slug, "plan_id": t.plan_id,
            "is_personal": t.is_personal, "enabled": t.enabled,
            "members": members, "projects": projects,
            "ovr": _ovr_dict(t),
        })
    return {"orgs": out}


def _ovr_dict(t) -> dict:
    return {"max_members": t.ovr_max_members, "max_projects": t.ovr_max_projects,
            "max_concurrent_turns": t.ovr_max_concurrent_turns,
            "monthly_tokens": t.ovr_monthly_tokens}


def _project_count_of(request: Request, tenant_id: int) -> int:
    """租户下项目数(原生 SQL 经组装根注入的 engine;不 import infra——
    架构红线「上层不得触碰 infrastructure」,Row 映射留在 infra 侧)。"""
    from sqlalchemy import text

    engine = getattr(state(request), "db_engine", None)
    if engine is None:
        return 0
    with engine.connect() as conn:
        return int(conn.execute(
            text("SELECT COUNT(*) FROM project WHERE tenant_id=:t"),
            {"t": tenant_id}).scalar() or 0)


@router.post("/api/orgs")
async def orgs_create(request: Request, body: TenantIn) -> dict:
    _admin(request)
    store = _store(request)
    u = current_session_user(request)
    owner_id = u.id if u else await asyncio.to_thread(store.first_superadmin_id)
    if owner_id is None:
        raise HTTPException(500, "系统没有超管账号(迁移未播种?)")
    slug = (body.slug or slugify(body.name))[:48]
    if await asyncio.to_thread(store.tenant_by_slug, slug) is not None:
        raise HTTPException(409, f"slug「{slug}」已被占用")
    plan_id = None
    if body.plan_name:
        p = await asyncio.to_thread(store.plan_by_name, body.plan_name)
        if p is None:
            raise HTTPException(404, f"plan「{body.plan_name}」不存在")
        plan_id = p.id
    t = await asyncio.to_thread(
        store.create_tenant, name=body.name, slug=slug,
        owner_user_id=owner_id, plan_id=plan_id)
    return {"org": {"id": t.id, "name": t.name, "slug": t.slug, "plan_id": t.plan_id}}


@router.get("/api/orgs/{slug}")
async def org_detail(request: Request, slug: str) -> dict:
    _admin(request)
    store = _store(request)
    t = await asyncio.to_thread(store.tenant_by_slug, slug)
    if t is None:
        raise HTTPException(404, "租户不存在")
    members = await asyncio.to_thread(store.members_of, t.id)
    plan = await asyncio.to_thread(store.plan_by_id, t.plan_id)
    return {
        "org": {"id": t.id, "name": t.name, "slug": t.slug,
                "is_personal": t.is_personal, "enabled": t.enabled,
                "owner_user_id": t.owner_user_id, "ovr": _ovr_dict(t)},
        "plan": ({"id": plan.id, "name": plan.name, "price_monthly": plan.price_monthly,
                  "max_members": plan.max_members, "max_projects": plan.max_projects,
                  "max_concurrent_turns": plan.max_concurrent_turns,
                  "monthly_token_quota": plan.monthly_token_quota}
                 if plan else None),
        "members": [{"user_id": m.user_id, "username": m.username,
                     "display_name": m.display_name, "role": m.role,
                     "is_superadmin": m.is_superadmin,
                     "providers": list(m.providers)} for m in members],
    }


class TenantPatch(BaseModel):
    name: str | None = None
    plan_name: str | None = None
    enabled: bool | None = None
    ovr_max_members: int | None = None
    ovr_max_projects: int | None = None
    ovr_max_concurrent_turns: int | None = None
    ovr_monthly_tokens: int | None = None
    clear_ovr: list[str] = Field(default_factory=list)  # ['max_members',...]


@router.patch("/api/orgs/{slug}")
async def org_patch(request: Request, slug: str, body: TenantPatch) -> dict:
    """更新租户:plan 切换/启停/限额覆盖(clear_ovr 清覆盖回 plan 默认)。

    pydantic 的 None 双义(未传/清空)用 exclude_unset 区分:覆盖字段传 null
    =清除;clear_ovr 是显式名单,防误清。"""
    _admin(request)
    store = _store(request)
    t = await asyncio.to_thread(store.tenant_by_slug, slug)
    if t is None:
        raise HTTPException(404, "租户不存在")
    fields: dict = {}
    sent = body.model_dump(exclude_unset=True)
    if sent.get("name"):
        fields["name"] = sent["name"]
    if "enabled" in sent:
        fields["enabled"] = 1 if sent["enabled"] else 0
    if "plan_name" in sent:
        if sent["plan_name"]:
            p = await asyncio.to_thread(store.plan_by_name, sent["plan_name"])
            if p is None:
                raise HTTPException(404, f"plan「{sent['plan_name']}」不存在")
            fields["plan_id"] = p.id
        else:
            fields["plan_id"] = None
    colmap = {"ovr_max_members": "ovr_max_members",
              "ovr_max_projects": "ovr_max_projects",
              "ovr_max_concurrent_turns": "ovr_max_concurrent_turns",
              "ovr_monthly_tokens": "ovr_monthly_tokens"}
    for k, col in colmap.items():
        if k in sent:
            fields[col] = sent[k]
    for name in body.clear_ovr:
        col = f"ovr_{name}"
        if col in colmap.values():
            fields[col] = None
    t2 = await asyncio.to_thread(store.update_tenant, t.id, **fields)
    return {"org": {"id": t2.id, "name": t2.name, "slug": t2.slug,
                    "enabled": t2.enabled, "ovr": _ovr_dict(t2)}}


# ---------------------------------------------------------------- 成员

class MemberIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=4, max_length=128)
    display_name: str = Field(default="", max_length=64)
    role: str = Field(default="member")


@router.post("/api/orgs/{slug}/members")
async def member_add(request: Request, slug: str, body: MemberIn) -> dict:
    """加成员:username 已存在则直接入组(多租户成员交叉是常态);
    不存在则建本地账号(password 必填,scrypt 落库)。"""
    _admin(request)
    store = _store(request)
    t = await asyncio.to_thread(store.tenant_by_slug, slug)
    if t is None:
        raise HTTPException(404, "租户不存在")
    if body.role not in ROLES:
        raise HTTPException(400, f"角色须为 {'/'.join(ROLES)}")
    u = await asyncio.to_thread(store.user_by_name, body.username)
    if u is None:
        u = await asyncio.to_thread(
            store.create_user, **{"username": body.username,
                                  "password": body.password,
                                  "display_name": body.display_name})
    m = await asyncio.to_thread(store.add_member, t.id, u.id, body.role)
    if m is None:
        raise HTTPException(409, "该成员已在租户中")
    return {"member": {"user_id": u.id, "username": u.username, "role": body.role}}


class RoleIn(BaseModel):
    role: str


@router.patch("/api/orgs/{slug}/members/{user_id}")
async def member_role(request: Request, slug: str, user_id: int, body: RoleIn) -> dict:
    _admin(request)
    store = _store(request)
    t = await asyncio.to_thread(store.tenant_by_slug, slug)
    if t is None:
        raise HTTPException(404, "租户不存在")
    if body.role not in ROLES:
        raise HTTPException(400, f"角色须为 {'/'.join(ROLES)}")
    ok = await asyncio.to_thread(store.set_role, t.id, user_id, body.role)
    if not ok:
        raise HTTPException(404, "成员不在该租户中")
    return {"ok": True}


@router.post("/api/orgs/{slug}/members/{user_id}/reset-password")
async def member_reset_password(
    request: Request, slug: str, user_id: int
) -> dict:
    """重置成员登录密码为默认值(123456)——平台管理员找回入口。
    只重置本地密码(password_hash),不动 identity;superadmin 自己
    也可被重置(排障场景)。"""
    _admin(request)
    store = _store(request)
    t = await asyncio.to_thread(store.tenant_by_slug, slug)
    if t is None:
        raise HTTPException(404, "租户不存在")
    m = await asyncio.to_thread(store.membership_of, t.id, user_id)
    if m is None:
        raise HTTPException(404, "成员不在该租户中")
    from domain.tenant import RESET_PASSWORD

    ok = await asyncio.to_thread(store.set_password, user_id, RESET_PASSWORD)
    if not ok:
        raise HTTPException(404, "用户不存在")
    return {"ok": True, "password": RESET_PASSWORD}


@router.delete("/api/orgs/{slug}/members/{user_id}")
async def member_remove(request: Request, slug: str, user_id: int) -> dict:
    """移除成员;owner 不可移除(租户必须始终有所有者)。"""
    _admin(request)
    store = _store(request)
    t = await asyncio.to_thread(store.tenant_by_slug, slug)
    if t is None:
        raise HTTPException(404, "租户不存在")
    ok = await asyncio.to_thread(store.remove_member, t.id, user_id)
    if not ok:
        raise HTTPException(400, "移除失败(不存在或为所有者)")
    return {"ok": True}
