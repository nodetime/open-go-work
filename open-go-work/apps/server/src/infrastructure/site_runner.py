"""兼容 shim(2026-11-23 site 域抽取)
真身 modules/site/infrastructure/site_runner.py。下个版本删除。"""
from modules.site.infrastructure.site_runner import SystemdSiteRunner  # noqa: F401
