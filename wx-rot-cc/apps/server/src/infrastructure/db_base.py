"""全仓 ORM DeclarativeBase 单源(P0 解环,2026-11-23 site 域抽取)。

Base 原居 repositories.py;site 域的 port_registry 反向取 Base 时与
repositories 的 import 区互拉成环。抽出为无依赖模块:repositories 与
modules/site/infrastructure/port_registry 共用,alembic env.py 的
metadata 单源语义不变(所有 Row 仍挂同一 Base)。
"""
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """平台主库(platform.db)全部表的注册底座。"""
