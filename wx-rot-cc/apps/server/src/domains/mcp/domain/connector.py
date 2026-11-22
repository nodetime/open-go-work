"""外部 MCP 连接器:厂商无关的注册条目(机制与实例分离)。

具体厂商(智谱 web-search-prime 等)只是 McpConnector 的一条数据:
endpoint + 凭证引用(本体在凭证域 cred_store)+ 来源 pack。新增厂商
= 加数据,零代码改动;厂商名禁止出现在本域的文件名/类名。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class McpConnector:
    """一个外部 MCP 连接器的注册描述。"""

    name: str                 # 服务名(pack .mcp.json 的 mcpServers key)
    description: str = ""     # 人读摘要(command/args/url/auth 引用字面量)
    endpoint: str = ""        # Streamable HTTP 端点(远程连接器;stdio 留空)
    credential_ref: str = ""  # 凭证引用(cred_store 键名),非凭证本体
    source_pack: str = ""     # 来源技能包名
