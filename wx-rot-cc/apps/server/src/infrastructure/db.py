"""SQLite + SQLAlchemy 2.0 引擎装配。"""
from __future__ import annotations

from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine


def make_engine(db_url: str) -> Engine:
    """sqlite 需开 foreign_keys;文件库自动建父目录。"""
    if db_url.startswith("sqlite:///") and db_url != "sqlite:///:memory:":
        path = Path(db_url.removeprefix("sqlite:///"))
        path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(db_url, echo=False)
    return engine
