"""MCP 服务注册表聚合:平台暴露/托管的服务条目与健康语义(观测面)。

条目由 registry_service 运行时聚合产出——具体服务(审批桥/站点工具/
外部连接器)都是数据,不进代码结构(机制与实例分离铁律)。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class HealthStatus:
    """健康两态 + 人读详情(healthy / degraded)。"""

    state: str  # "healthy" | "degraded"
    detail: str = ""

    @property
    def is_healthy(self) -> bool:
        return self.state == "healthy"


@dataclass(frozen=True, slots=True)
class McpToolRef:
    """服务暴露的一个工具引用(名字 + 人读描述)。"""

    name: str
    description: str = ""


@dataclass(frozen=True, slots=True)
class McpServiceEntry:
    """注册表条目:平台自产 server(Expose)或托管配置(Host)。"""

    name: str
    title: str
    description: str
    transport: str
    health: HealthStatus
    tools: tuple[McpToolRef, ...] = ()
