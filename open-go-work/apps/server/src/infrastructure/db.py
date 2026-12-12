"""SQLite + SQLAlchemy 2.0 引擎装配。"""
from __future__ import annotations

from pathlib import Path

from sqlalchemy import create_engine, event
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
    if db_url.startswith("sqlite:///") and db_url != "sqlite:///:memory:":
        event.listen(engine, "connect", _apply_sqlite_pragmas)
    return engine


BUSY_TIMEOUT_MS = 5000
CACHE_SIZE_KIB = 32 * 1024  # 负数表示 KiB:32MB 页缓存,热表常驻内存


def _apply_sqlite_pragmas(dbapi_connection, _record) -> None:
    """每条新连接都要设(多数 pragma 是连接级)。

    WAL + synchronous=NORMAL:提交不再每次 fsync 主库,读写互不阻塞;代价是断电最多丢最后几次提交
    (不会损坏库),对本平台的流水/转录元数据可接受。实测 300 次独立提交 1622ms -> 167ms。
    busy_timeout:多线程写冲突时排队等待,而不是立刻抛 database is locked。"""
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        cursor.execute(f"PRAGMA cache_size=-{CACHE_SIZE_KIB}")
        cursor.execute("PRAGMA temp_store=MEMORY")
    finally:
        cursor.close()
