"""平台管理鉴权原语:全仓唯一出处(P0 收敛,2026-11-23)。

此前 _admin 语义三处人肉同步(api/routes.py、域路由、main.py 挂载门),
安全语义靠纪律保持一致,漂移即越权事故——收拢为两个原语:

- require_admin:FastAPI 依赖(Depends)/直调两用,普通路由用
- admin_gate:ASGI 中间件工厂,给 mount 的子应用(MCP /mcp)用——
  mount 不继承平台中间件,须单独套门

语义(与 2026-10 收敛前完全一致,行为零变化):
设置 admin_key → 校验 X-Admin-Key 头,不符 401;
未设置 → 仅放行本机回环(公网裸奔的最后防线)。
"""
from __future__ import annotations

from fastapi import HTTPException, Request

LOOPBACK_HOSTS = ("127.0.0.1", "::1", "localhost")


def require_admin(request: Request) -> None:
    """管理台鉴权:路由直调或 Depends(require_admin) 皆可。"""
    key = request.app.state.settings.admin_key
    if not key:
        host = request.client.host if request.client else ""
        if host not in LOOPBACK_HOSTS:
            raise HTTPException(401, "管理台未设置 admin_key,仅允许本机访问")
        return
    if request.headers.get("x-admin-key") != key:
        raise HTTPException(401, "无效的 X-Admin-Key")


def admin_gate(inner, settings):
    """ASGI 门:给 mount 的子应用套 require_admin 同语义校验。

    settings 显式传入(子应用的 app.state 不连主应用,不能内取)。
    """

    async def gate(scope, receive, send):
        if scope["type"] == "http":
            from fastapi.responses import JSONResponse

            key = settings.admin_key
            supplied = ""
            for h, v in scope.get("headers") or []:
                if h == b"x-admin-key":
                    supplied = v.decode("latin-1")
                    break
            host = (scope.get("client") or [None])[0]
            if key and supplied != key:
                await JSONResponse(
                    {"detail": "无效的 X-Admin-Key"}, status_code=401
                )(scope, receive, send)
                return
            if not key and host not in LOOPBACK_HOSTS:
                await JSONResponse(
                    {"detail": "管理台未设置 admin_key,仅允许本机访问"},
                    status_code=401,
                )(scope, receive, send)
                return
        await inner(scope, receive, send)

    return gate
