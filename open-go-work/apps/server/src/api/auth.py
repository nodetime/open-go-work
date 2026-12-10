"""平台管理鉴权原语:全仓唯一出处(P0 收敛,2026-11-23)。

此前 _admin 语义三处人肉同步(api/routes.py、域路由、main.py 挂载门),
安全语义靠纪律保持一致,漂移即越权事故——收拢为两个原语:

- require_admin:FastAPI 依赖(Depends)/直调两用,普通路由用
- admin_gate:ASGI 中间件工厂,给 mount 的子应用(MCP /mcp)用——
  mount 不继承平台中间件,须单独套门
- admin_key_accepted:鉴权核心(P2 2026-12-03 抽出)——HTTP 头与
  WS 首条 auth 消息共用,语义只有这一处出处

语义(与 2026-10 收敛前完全一致,行为零变化):
设置 admin_key → 校验 X-Admin-Key 头,不符 401;
未设置 → 仅放行本机回环(公网裸奔的最后防线)。
"""
from __future__ import annotations

import hmac

from fastapi import HTTPException, Request

LOOPBACK_HOSTS = ("127.0.0.1", "::1", "localhost")


def admin_key_accepted(admin_key: str, supplied: str, client_host: str) -> bool:
    """鉴权核心:供应值(key)与来源(host)是否放行。

    HTTP X-Admin-Key 头与 WS 首条 auth 消息共用——浏览器 new WebSocket()
    带不了自定义 header,WS 走消息体供应,key 绝不进 URL query(会进日志)。
    """
    if not admin_key:
        return client_host in LOOPBACK_HOSTS
    # 12-05 审计修复:常数时间比较防时序侧信道(逐字节早退的 == 会泄露前缀)
    return hmac.compare_digest(supplied.encode(), admin_key.encode())


def require_admin(request: Request) -> None:
    """管理台鉴权:路由直调或 Depends(require_admin) 皆可。

    双轨(P0 多租户基座):X-Admin-Key(原有,前端 localStorage)∥
    ogw_session cookie(session 登录,superadmin 等价)。任一过即放行;
    都不过按原语义报 401。"""
    key = request.app.state.settings.admin_key
    host = request.client.host if request.client else ""
    if admin_key_accepted(key, request.headers.get("x-admin-key") or "", host):
        return
    user = current_session_user(request)
    if user is not None:
        if user.is_superadmin:
            return
        # 已登录但非超管:身份已认证,是权限问题不是凭证问题(评审 #7)
        raise HTTPException(403, "已登录但无管理员权限")
    if not key:
        raise HTTPException(401, "管理台未设置 admin_key,仅允许本机访问")
    raise HTTPException(401, "无效的 X-Admin-Key")


SESSION_COOKIE = "ogw_session"


def current_session_user(request: Request):
    """ogw_session cookie → 有效会话的 user;无/过期/未装配返回 None。

    SQLite 同步查,登录低频且单行主键查,事件循环里的这一跳可忽略;
    装配缺失(旧测试 app)静默降级为「无 session」。"""
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    store = getattr(request.app.state, "tenant_store", None)
    if store is None:
        return None
    return request.app.state.tenant_store.user_of_session(token)


def ws_auth_accepted(app, settings, supplied: str, host: str, cookies) -> bool:
    """WS 鉴权双轨(P0 多租户,2026-12-11 用户实报终端连不上):
    首条消息的 key(HTTP 同款)∥ 握手携带的 ogw_session cookie
    (superadmin 等价)。浏览器 WebSocket 同源自动带 cookie——session
    登录后 key 为空,单轨必拒;与 require_admin 双轨对称,单一人出处。"""
    if admin_key_accepted(settings.admin_key, supplied, host):
        return True
    token = cookies.get(SESSION_COOKIE) if cookies else None
    if not token:
        return False
    store = getattr(app.state, "tenant_store", None)
    if store is None:
        return False
    u = store.user_of_session(token)
    return u is not None and u.is_superadmin


def admin_gate(inner, settings):
    """ASGI 门:给 mount 的子应用套 require_admin 同语义校验。

    settings 显式传入(子应用的 app.state 不连主应用,不能内取)。
    """

    async def gate(scope, receive, send):
        if scope["type"] == "http":
            from fastapi.responses import JSONResponse

            supplied = ""
            for h, v in scope.get("headers") or []:
                if h == b"x-admin-key":
                    supplied = v.decode("latin-1")
                    break
            host = (scope.get("client") or [None])[0] or ""
            if not admin_key_accepted(settings.admin_key, supplied, host):
                detail = (
                    "管理台未设置 admin_key,仅允许本机访问"
                    if not settings.admin_key else "无效的 X-Admin-Key"
                )
                await JSONResponse({"detail": detail}, status_code=401)(
                    scope, receive, send)
                return
        await inner(scope, receive, send)

    return gate
