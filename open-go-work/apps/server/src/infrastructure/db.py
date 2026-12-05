"""SQLite + SQLAlchemy 2.0 引擎装配。"""
from __future__ import annotations

from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine


def make_engine(db_url: str) -> Engine:
    """文件库自动建父目录。

    FK 说明(12-05 审计修正):列声明了 ForeignKey 但 sqlite 引擎默认
    pragma foreign_keys=off(连接级开关,这里从未开)——当前 FK 不生效,
    完整性靠仓储层手写级联维护;直接开 pragma 会让存量孤儿行(已实证)
    卡住写路径,须先清洗数据再开,单独评估(见深审报告冷档)。
    """
    if db_url.startswith("sqlite:///") and db_url != "sqlite:///:memory:":
        path = Path(db_url.removeprefix("sqlite:///"))
        path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(db_url, echo=False)
    return engine
