"""项目归属解析:新建/导入项目挂到谁名下。

多租户 P0:归属在租户不在微信身份。取当前登录用户(无 session 时退首个超管)的个人租户;
解析不到(未启用租户、无超管)返回 (None, None),项目按无归属创建,与升级前行为一致。
"""
from fastapi import Request

from api.auth import current_session_user


def resolve_personal_ownership(request: Request) -> tuple[int | None, int | None]:
    """返回 (tenant_id, owner_user_id)。"""
    tenants = getattr(request.app.state, "tenant_store", None)
    user = current_session_user(request)
    if user is None and tenants is not None:
        admin_id = tenants.first_superadmin_id()
        user = tenants.user_by_id(admin_id) if admin_id else None
    if user is None:
        return None, None
    if tenants is None:
        return None, user.id
    for membership in tenants.memberships_of_user(user.id):
        if membership.role != "owner":
            continue
        tenant = tenants.tenant_by_id(membership.tenant_id)
        if tenant is not None and tenant.is_personal:
            return tenant.id, user.id
    return None, user.id
