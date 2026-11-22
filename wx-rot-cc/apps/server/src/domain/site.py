"""兼容 shim(2026-11-23 site 域抽取):真身 modules/site/domain/site.py。

旧 import 路径保持可用一个版本,下个版本删除;新代码一律走
`from modules.site.domain.site import ...`。
"""
from modules.site.domain.site import *  # noqa: F401,F403
from modules.site.domain.site import (  # noqa: F401  # 常用显式名单(静态可见)
    PortEntry,
    Site,
    SiteError,
    SiteNotFound,
    SitePortConflict,
    SiteQuotaExceeded,
    SiteStartError,
    validate_site_name,
)
