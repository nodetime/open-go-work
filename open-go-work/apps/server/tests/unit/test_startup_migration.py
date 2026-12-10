"""启动自动迁移:老库跑增量、新库盖戳(事故 2026-10-17 的结构性预防)。

迁移链只管增量列、从不建全量表——表由应用层 create_all 建。故:
有 alembic_version 的库 upgrade head 补列;没有的(新装/空库)说明
schema 已是最新,重放增量只会撞 no such table,直接 stamp head。
"""
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

from alembic import command
from alembic.config import Config

ROOT = Path(__file__).resolve().parents[2]

# 子进程里先装好宿主日志再跑一次迁移,报告迁移之后日志配置是否还在
LOGGING_PROBE = """
import json, logging, sys
from alembic import command
from alembic.config import Config

marker = logging.NullHandler()
root = logging.getLogger()
root.handlers = [marker]
root.setLevel(logging.INFO)
probe = logging.getLogger("probe.existing")
command.stamp(Config(sys.argv[1]), "head")
print(json.dumps({
    "handlers_kept": root.handlers == [marker],
    "root_level": logging.getLevelName(root.level),
    "probe_disabled": probe.disabled,
}))
"""


def _cfg(db: Path) -> Config:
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
    assert ver == "e022" and "trace_id" in cols and "msg_uuid" in cols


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
    assert ver == "e022" and "trace_id" in cols  # head 随 e022 前移(节点 SSH 连接信息列)


def test_进程内迁移不动宿主已配置的日志(tmp_path):
    """服务启动末尾在进程内跑迁移,走的就是这个入口。env.py 见到 ini 就 fileConfig:
    禁用所有已存在的日志器、把根处理器换成 ini 里那一个——启动之后应用的 INFO 日志
    (访问行、会话、节点)全都进不了日志。命令行单独跑迁移时根上没有处理器,照旧读 ini。

    放子进程里跑:一旦破坏,会波及同一 pytest 进程里之后的用例。"""
    completed = subprocess.run(
        [sys.executable, "-c", LOGGING_PROBE, str(ROOT / "alembic.ini")],
        env={**os.environ, "OGW_DB_PATH": str(tmp_path / "host.db")},
        capture_output=True, text=True, timeout=60, check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout.strip().splitlines()[-1]) == {
        "handlers_kept": True, "root_level": "INFO", "probe_disabled": False}
