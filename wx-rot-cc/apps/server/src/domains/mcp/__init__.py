"""MCP 域门面:组装根(main.py)只从这里 import。

域内四层:domain(聚合+端口)/ application(用例)/ infrastructure
(适配器)/ api(路由)。铁律「机制与实例分离」:外部厂商连接器(智谱
等)是注册数据,不进代码结构;厂商名禁止出现在域文件/类名。

设计:work/p1/deliver/2026-11-22-mcp-domain-design.md(2026-11-22 收敛,
决策:B 单域 / 前端同批 / 旧路径留一版 re-export shim)。
"""
from domains.mcp.application.registry_service import bridge_entry, overview  # noqa: F401
from domains.mcp.infrastructure.approve_bridge import (  # noqa: F401
    ensure_files as ensure_approval_files,
)
from domains.mcp.infrastructure.site_tools import create_site_mcp  # noqa: F401

from domains.mcp.api.routes import router as mcp_router  # noqa: F401
