"""/api/mcp:平台 MCP 服务清单(设置页板块)。

(2026-11-22 MCP 域收敛:自 api/routes.py 的 /api/mcp 段迁出;行为零变化。)

清单逻辑在 application/registry_service(用例);本层只做鉴权与装配。
_admin 与 api/routes._admin 同语义——域路由不反向 import 主路由(防环),
两处实现保持一致。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from domains.mcp.application.registry_service import bridge_entry, overview

router = APIRouter()


def _admin(request: Request) -> None:
    key = request.app.state.settings.admin_key
    if not key:
        # 未设 key:仅放行本机回环——公网部署裸奔的最后防线
        host = request.client.host if request.client else ""
        if host not in ("127.0.0.1", "::1", "localhost"):
            raise HTTPException(401, "管理台未设置 admin_key,仅允许本机访问")
        return
    if request.headers.get("x-admin-key") != key:
        raise HTTPException(401, "无效的 X-Admin-Key")


@router.get("/api/mcp")
async def mcp_servers(request: Request) -> dict:
    """平台 MCP 服务清单:挂给 CC 子进程的服务、工具与健康。

    现役:wxrot 热审批桥(权限/计划/提问递审批卡);扩展位:出站消息、
    已注册外部连接器(数据驱动,经 registry_service 聚合)等。
    """
    _admin(request)
    settings = request.app.state.settings
    bridge_cfg = settings.approval_mcp_config.parent / "approve-bridge.json"
    recent = [
        {
            "tool_name": a["tool_name"], "kind": a["kind"],
            "status": a["status"], "at": a.get("decided_at") or a.get("created_at"),
        }
        for a in request.app.state.approvals.list()[:5]
    ]
    return overview(
        [bridge_entry(bridge_cfg)], recent,
        window_sec=settings.approval_window_sec,
    )
