"""兼容 shim(2026-11-22 MCP 域收敛):真身 modules/mcp/infrastructure/site_tools.py。

旧 import 路径保持可用一个版本,下个版本删除;新代码一律走
`from modules.mcp import create_site_mcp`(域门面)。
"""
from modules.mcp.infrastructure.site_tools import create_site_mcp

__all__ = ["create_site_mcp"]
