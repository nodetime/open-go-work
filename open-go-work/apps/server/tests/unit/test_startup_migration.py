"""启动自动迁移:老库跑增量、新库盖戳(事故 2026-10-17 的结构性预防)。

迁移链只管增量列、从不建全量表——表由应用层 create_all 建。故:
有 alembic_version 的库 upgrade head 补列;没有的(新装/空库)说明
schema 已是最新,重放增量只会撞 no such table,直接 stamp head。
"""
import sqlite3
from pathlib import Path

from alembic import command
from alembic.config import Config

ROOT = Path(__file__).resolve().parents[2]


def _cfg(db: Path) -> Config:
    import os
    os.environ["OGW_DB_PATH"] = str(db)
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    return cfg


def test_老库停在e010_启动upgrade补出trace_id(tmp_path):
    """事故复现:库 e010、代码带 e011,upgrade head 必须补上列。"""
    db = tmp_path / "old.db"
    c = sqlite3.connect(db)
    c.executescript(
        "CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL);"
        "INSERT INTO alembic_version VALUES ('e010');"
        "CREATE TABLE project (id INTEGER PRIMARY KEY, sender TEXT, name TEXT,"
        " cwd TEXT, executor TEXT, current_session_id INTEGER, created_at DATETIME);" +
        "CREATE TABLE turn_event (id INTEGER PRIMARY KEY, session_id TEXT,"
        " turn_no INTEGER, seq INTEGER, kind TEXT, tool TEXT, text TEXT,"
        " payload TEXT, outbound_id INTEGER, created_at DATETIME);"
        # e013 要 ALTER chat_session(真实 e010 库必有)
        "CREATE TABLE chat_session (id INTEGER PRIMARY KEY, project_id INTEGER,"
        " title TEXT, cc_session_id TEXT, sid_origin TEXT, model_alias TEXT,"
        " created_at DATETIME, updated_at DATETIME);"
        # e008 建的 model_config(真实 e010 老库必有;e018 要 ALTER 它)
        "CREATE TABLE model_config (id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " alias VARCHAR(64) NOT NULL UNIQUE, litellm_model VARCHAR(128) NOT NULL,"
        " base_url VARCHAR(256), api_key VARCHAR(256), is_default BOOLEAN,"
        " is_vision BOOLEAN, enabled BOOLEAN, remark VARCHAR(128),"
        " created_at DATETIME, updated_at DATETIME);")
    c.commit()
    c.close()
    command.upgrade(_cfg(db), "head")
    c = sqlite3.connect(db)
    ver = c.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    cols = [r[1] for r in c.execute("PRAGMA table_info(turn_event)")]
    c.close()
    # head:…e013(模式列)→ e014(端口登记)→ e015(uuid 对账两列)
    assert ver == "e019" and "trace_id" in cols and "msg_uuid" in cols


def test_新库无版本戳_启动stamp到head不动表(tmp_path):
    """新装:各 Store create_all 已建最新表,stamp 只盖版本不重放增量。"""
    db = tmp_path / "fresh.db"
    c = sqlite3.connect(db)
    c.execute(
        "CREATE TABLE turn_event (id INTEGER PRIMARY KEY, trace_id TEXT);")
    c.commit()
    c.close()
    command.stamp(_cfg(db), "head")
    c = sqlite3.connect(db)
    ver = c.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    cols = [r[1] for r in c.execute("PRAGMA table_info(turn_event)")]
    c.close()
    assert ver == "e019" and "trace_id" in cols  # head 随 e018 前移(模型窗口列)
