"""site 域门面(2026-11-23 域抽取,第二域):组装根只从这里 import。

域内四层同 modules/mcp;站点=项目级临时服务发布(ADR-013):配额→
端口仲裁两查→systemd user unit 托管→探活→双写(项目 site.db +
平台 port_registry)。容器化路线落地后 runner 换 compose 实现,
DB 模型与协议通用。
"""
from modules.site.application.site_service import SiteService  # noqa: F401
from modules.site.infrastructure.port_registry import SqlitePortRegistry  # noqa: F401
from modules.site.infrastructure.site_runner import SystemdSiteRunner  # noqa: F401
from modules.site.infrastructure.site_store import SqliteSiteStore  # noqa: F401

from modules.site.api.routes import router as site_router  # noqa: F401
