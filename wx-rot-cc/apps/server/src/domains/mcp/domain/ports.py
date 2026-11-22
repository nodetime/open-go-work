"""MCP 域端口:跨域协作只经协议,不 import 别域实现;组装根(main.py)注入。

SiteOps 迁自 infrastructure/mcp_server.py(ADR-013 §0 契约原样);
McpProber 是通用端点探测的抽象(基础设施 connector_probe 实现)。
"""
from __future__ import annotations

import builtins
from typing import Any, Protocol


class SiteOps(Protocol):
    """站点服务端口(ADR-013 §0 契约;真身 application/site_service.py)。"""

    def publish(
        self, project_id: int, name: str, dir: str, cmd: str,
        port: int | None = None,
    ) -> Any: ...

    def pause(self, project_id: int, name: str) -> Any: ...

    def resume(self, project_id: int, name: str) -> Any: ...

    def delete(self, project_id: int, name: str) -> object: ...

    # 注解用 builtins.list:类内 def list 会遮蔽内建,mypy 对后续
    # list[...] 注解会误判成方法类型(实案)
    def list(self, project_id: int) -> builtins.list[Any]: ...

    def probe_all(self) -> builtins.list[tuple[int, str, bool]]: ...


class McpProber(Protocol):
    """外部 MCP 端点探测端口:端点+凭证 → 三态(ok/invalid/blocked)。

    机制与实例分离:探测任何 Streamable HTTP MCP 端点,不认识具体厂商;
    真身 mcp/infrastructure/connector_probe,凭证域测活经此端口复用。
    """

    async def __call__(self, endpoint: str, credential: str) -> dict: ...
