"""兼容 shim(2026-11-23 site 域抽取):真身 modules/site/application/site_service.py。下个版本删除。"""
from modules.site.application.site_service import *  # noqa: F401,F403
from modules.site.application.site_service import SiteService  # noqa: F401
