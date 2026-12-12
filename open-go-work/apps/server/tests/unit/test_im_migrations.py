"""e027-e029(飞书绑定/钉钉绑定/IM 端点)在老库上的升级、降级与幂等。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import sqlalchemy as sa
from alembic import command
from test_startup_migration import _cfg

IM_TABLES = ("feishu_binding", "dingtalk_binding", "im_endpoint")


def _tables(db: Path) -> set[str]:
    conn = sqlite3.connect(db)
    try:
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        conn.close()


def _old_db(db: Path) -> None:
    """e010 时代的老库(与 test_startup_migration 同款最小表集)。"""
    conn = sqlite3.connect(db)
    conn.executescript(
        "CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL);"
        "INSERT INTO alembic_version VALUES ('e010');"
        "CREATE TABLE project (id INTEGER PRIMARY KEY, sender TEXT, name TEXT,"
        " cwd TEXT, executor TEXT, current_session_id INTEGER, created_at DATETIME);"
        "CREATE TABLE turn_event (id INTEGER PRIMARY KEY, session_id TEXT,"
        " turn_no INTEGER, seq INTEGER, kind TEXT, tool TEXT, text TEXT,"
        " payload TEXT, outbound_id INTEGER, created_at DATETIME);"
        "CREATE TABLE chat_session (id INTEGER PRIMARY KEY, project_id INTEGER,"
        " title TEXT, cc_session_id TEXT, sid_origin TEXT, model_alias TEXT,"
        " created_at DATETIME, updated_at DATETIME);"
        "CREATE TABLE model_config (id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " alias VARCHAR(64) NOT NULL UNIQUE, litellm_model VARCHAR(128) NOT NULL,"
        " base_url VARCHAR(256), api_key VARCHAR(256), is_default BOOLEAN,"
        " is_vision BOOLEAN, enabled BOOLEAN, remark VARCHAR(128),"
        " created_at DATETIME, updated_at DATETIME);"
    )
    conn.commit()
    conn.close()


def test_should_create_all_im_tables_when_upgrading_an_old_database(tmp_path: Path) -> None:
    db = tmp_path / "old.db"
    _old_db(db)
    command.upgrade(_cfg(db), "head")
    assert set(IM_TABLES) <= _tables(db)


def test_should_be_idempotent_when_tables_already_exist_from_create_all(tmp_path: Path) -> None:
    """全新库由应用 create_all 先建表,迁移随后重放时不能撞 table already exists。"""
    db = tmp_path / "old.db"
    _old_db(db)
    cfg = _cfg(db)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "e026")
    assert not (set(IM_TABLES) & _tables(db))  # 降级真的清掉了
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE im_endpoint (sender VARCHAR(128) PRIMARY KEY, channel VARCHAR(16))")
    conn.commit()
    conn.close()
    command.upgrade(cfg, "head")  # 表已存在也要平稳通过
    assert set(IM_TABLES) <= _tables(db)


def test_should_backfill_endpoints_on_an_upgraded_database(tmp_path: Path) -> None:
    """升级后首次启动:e029 之前就存在的飞书/钉钉会话被补登记,并与新会话共用项目。"""
    from infrastructure.db import make_engine
    from infrastructure.repositories import SqliteProjectStore

    db = tmp_path / "up.db"
    store = SqliteProjectStore(make_engine(f"sqlite:///{db}"), work_root=tmp_path / "w")
    legacy = store.ensure_default("feishu:oc_legacy")  # 老逻辑建出的会话级默认项目
    store.assign_unowned("feishu:oc_legacy", 1, 1)
    engine = sa.create_engine(f"sqlite:///{db}")
    with engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM im_endpoint"))  # 模拟升级前没有端点表数据
    assert store.backfill_endpoints() == 1
    assert store.ensure_default("feishu:oc_legacy").id == legacy.id  # 老会话沿用原项目
    store.bind_endpoint("dingtalk:g:new", "dingtalk", tenant_id=1, owner_user_id=1)
    assert store.ensure_default("dingtalk:g:new").id == legacy.id  # 新会话落到同一个默认项目
