"""SQLite 连接参数:文件库开 WAL + synchronous=NORMAL(写入吞吐的第一大头)。"""
from __future__ import annotations

from pathlib import Path

from sqlalchemy import text

from infrastructure.db import make_engine


def _pragma(engine, name: str):
    with engine.connect() as conn:
        return conn.execute(text(f"PRAGMA {name}")).scalar_one()


def test_should_use_wal_and_normal_sync_on_file_databases(tmp_path: Path) -> None:
    engine = make_engine(f"sqlite:///{tmp_path}/a.db")
    assert str(_pragma(engine, "journal_mode")).lower() == "wal"
    assert _pragma(engine, "synchronous") == 1  # NORMAL
    assert _pragma(engine, "busy_timeout") >= 5000  # 写冲突时等一会儿而不是立刻 database is locked


def test_should_apply_pragmas_to_every_new_connection(tmp_path: Path) -> None:
    engine = make_engine(f"sqlite:///{tmp_path}/b.db")
    first = engine.raw_connection()
    second = engine.raw_connection()  # 池里第二条连接也要有
    try:
        for raw in (first, second):
            assert raw.execute("PRAGMA synchronous").fetchone()[0] == 1
    finally:
        first.close()
        second.close()


def test_should_leave_in_memory_databases_alone() -> None:
    engine = make_engine("sqlite:///:memory:")
    assert str(_pragma(engine, "journal_mode")).lower() == "memory"
