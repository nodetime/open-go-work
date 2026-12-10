"""e008 迁移:旧 project_session 归位 chat_session、cwd 绝对化、env 种子停用。

env 写入一律走 monkeypatch.setenv(migrations/env.py 在 command.upgrade 时读
Settings() 即当时进程环境,setenv 先行即生效),不直写 os.environ 污染同进程。
"""
from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.config import Config

SERVER_ROOT = Path(__file__).resolve().parents[2]


def run(db: Path, rev: str, monkeypatch) -> None:
    monkeypatch.setenv("OGW_DB_PATH", str(db))  # migrations/env.py 从 Settings 取库地址
    cfg = Config(str(SERVER_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(SERVER_ROOT / "migrations"))
    command.upgrade(cfg, rev)


def test_旧会话归位与cwd修正与种子(tmp_path, monkeypatch):
    monkeypatch.setenv("OGW_VISION_MODEL", "glm-5.3-flash")
    db = tmp_path / "db.sqlite"
    run(db, "e006", monkeypatch)  # 先到项目制,造旧数据
    eng = sa.create_engine(f"sqlite:///{db}")
    with eng.begin() as c:
        c.execute(sa.text(
            "INSERT INTO project (sender,name,cwd,executor,created_at) "
            "VALUES ('u1','默认','..','local',CURRENT_TIMESTAMP)"))
        c.execute(sa.text(
            "INSERT INTO project_session (project_id,session_id,updated_at) "
            "VALUES (1,'old-sid',CURRENT_TIMESTAMP)"))
    run(db, "e008", monkeypatch)
    with eng.begin() as c:
        sid, title = c.execute(sa.text(
            "SELECT cc_session_id,title FROM chat_session")).one()
        assert (sid, title) == ("old-sid", "历史会话")
        ptr = c.execute(sa.text(
            "SELECT current_session_id FROM project WHERE id=1")).scalar()
        assert ptr is not None
        cwd = c.execute(sa.text("SELECT cwd FROM project WHERE id=1")).scalar_one()
        assert Path(cwd).is_absolute() and cwd.endswith("work/p1")
        assert Path(cwd).is_dir()
        seed = c.execute(sa.text(
            "SELECT litellm_model,enabled FROM model_config "
            "WHERE alias='glm-5.3-flash'")).one()
        assert seed == ("openai/glm-5.3-flash", 0)  # 停用:运行时退 env 直连
        left = c.execute(sa.text(
            "SELECT name FROM sqlite_master WHERE name='project_session'")).first()
        assert left is None  # 旧表已删
    eng.dispose()


def test_种子同值去重_迁移成功且只落一条(tmp_path, monkeypatch):
    """OGW_VISION_MODEL 与 OGW_CLAUDE_MODEL 同值:去重避免撞 alias UNIQUE。

    简单跳过第二条(vision 种子优先保留标记),迁移不炸、种子只有一行。
    """
    monkeypatch.setenv("OGW_VISION_MODEL", "glm-5.3")
    monkeypatch.setenv("OGW_CLAUDE_MODEL", "glm-5.3")
    db = tmp_path / "db.sqlite"
    run(db, "e006", monkeypatch)
    eng = sa.create_engine(f"sqlite:///{db}")
    with eng.begin() as c:
        c.execute(sa.text(
            "INSERT INTO project (sender,name,cwd,executor,created_at) "
            "VALUES ('u1','默认','..','local',CURRENT_TIMESTAMP)"))
    run(db, "e008", monkeypatch)
    with eng.begin() as c:
        rows = c.execute(sa.text(
            "SELECT alias,litellm_model,is_default,is_vision,enabled "
            "FROM model_config")).fetchall()
        assert rows == [("glm-5.3", "openai/glm-5.3", 0, 1, 0)]  # 只留 vision 种子
    eng.dispose()


def test_e009_加result列_存量行补空串(tmp_path, monkeypatch):
    """升级路径:旧库 plan_request 无 result 列 → e009 补列带默认空串。"""
    import sqlite3
    db = tmp_path / "old.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE plan_request (id INTEGER PRIMARY KEY AUTOINCREMENT,"
              "sender VARCHAR(64), plan_text TEXT, session_id VARCHAR(128),"
              "cwd VARCHAR(256), status VARCHAR(16) DEFAULT 'pending',"
              "created_at DATETIME)")
    c.execute("INSERT INTO plan_request (sender, plan_text, status, created_at)"
              " VALUES ('wxid_old', '旧方案', 'cancelled', '2026-09-01 00:00:00')")
    # 真实 e008 库必有 chat_session(e008 建);e010 要 ALTER 它
    # 真实 e008 库亦必有 project(e001 起);e012 要 ALTER 它
    c.execute("CREATE TABLE project (id INTEGER PRIMARY KEY, sender VARCHAR(64),"
              " name VARCHAR(32), cwd VARCHAR(256), executor VARCHAR(16),"
              " current_session_id INTEGER, created_at DATETIME)")
    c.execute("CREATE TABLE chat_session (id INTEGER PRIMARY KEY AUTOINCREMENT,"
              "project_id INTEGER, title VARCHAR(64), cc_session_id VARCHAR(128),"
              "model_alias VARCHAR(64), created_at DATETIME, updated_at DATETIME)")
    # 真实 e008 库亦必有 turn_event(更早由 create_all 建立);e011 要 ALTER 它
    c.execute("CREATE TABLE turn_event (id INTEGER PRIMARY KEY AUTOINCREMENT,"
              "session_id INTEGER, turn_no INTEGER, seq INTEGER, kind VARCHAR(16),"
              "tool VARCHAR(64), text TEXT, payload TEXT, outbound_id INTEGER,"
              "created_at DATETIME)")
    # 真实 e008 库必有 model_config(e008 建);e018 要 ALTER 它
    c.execute("CREATE TABLE model_config (id INTEGER PRIMARY KEY AUTOINCREMENT,"
              "alias VARCHAR(64) NOT NULL UNIQUE, litellm_model VARCHAR(128) NOT NULL,"
              "base_url VARCHAR(256), api_key VARCHAR(256), is_default BOOLEAN,"
              "is_vision BOOLEAN, enabled BOOLEAN, remark VARCHAR(128),"
              "created_at DATETIME, updated_at DATETIME)")
    c.execute("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
    c.execute("INSERT INTO alembic_version VALUES ('e008')")  # 旧库已升到 e008
    c.commit()
    c.close()
    monkeypatch.setenv("OGW_DB_PATH", str(db))
    run(db, "head", monkeypatch)
    c = sqlite3.connect(db)
    rows = c.execute("SELECT sender, result FROM plan_request").fetchall()
    version = c.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    c.close()
    assert rows == [("wxid_old", "")]  # 存量行补空串,不炸 NOT NULL
    # head: …e015(uuid 对账) → e016(提交落库) → e017(决策底稿) → e018(模型窗口列)
    assert version == "e023"


def test_e015_uuid对账两列_升级补列_降级删列_存量不回填(tmp_path, monkeypatch):
    """P0 S1 迁移:msg_uuid/absorbed_uuids 可空加入,存量行保持 NULL;
    downgrade 对称删列(仿 e011 trace_id 的写法)。"""
    import sqlite3
    db = tmp_path / "old.db"
    c = sqlite3.connect(db)
    # 真实 e014 库的 turn_event 已带 trace_id(e011 补的)
    c.execute("CREATE TABLE turn_event (id INTEGER PRIMARY KEY AUTOINCREMENT,"
              "session_id INTEGER, turn_no INTEGER, seq INTEGER, kind VARCHAR(16),"
              "tool VARCHAR(64), text TEXT, payload TEXT, outbound_id INTEGER,"
              "trace_id TEXT, created_at DATETIME)")
    c.execute("INSERT INTO turn_event (session_id, turn_no, seq, kind, trace_id)"
              " VALUES (1, 1, 1, 'prompt', 't-1')")
    c.execute("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
    c.execute("INSERT INTO alembic_version VALUES ('e014')")
    c.commit()
    c.close()

    def _cols() -> list[str]:
        conn = sqlite3.connect(db)
        out = [r[1] for r in conn.execute("PRAGMA table_info(turn_event)")]
        conn.close()
        return out

    monkeypatch.setenv("OGW_DB_PATH", str(db))
    run(db, "e015", monkeypatch)  # 升级:补两列
    assert {"msg_uuid", "absorbed_uuids"} <= set(_cols())
    conn = sqlite3.connect(db)
    row = conn.execute(
        "SELECT msg_uuid, absorbed_uuids FROM turn_event WHERE seq=1").fetchone()
    ver = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    conn.close()
    assert row == (None, None)  # 存量不回填:旧数据无对账语义
    assert ver == "e015"

    cfg = Config(str(SERVER_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(SERVER_ROOT / "migrations"))
    command.downgrade(cfg, "e014")  # 降级:对称删列
    assert not ({"msg_uuid", "absorbed_uuids"} & set(_cols()))


def test_e016_message_submission_升级建表_降级删表_列齐(tmp_path, monkeypatch):
    """P5 迁移:提交落库表 up 建全量列与索引、down 对称删表。"""
    import sqlite3
    db = tmp_path / "old.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
    c.execute("INSERT INTO alembic_version VALUES ('e015')")
    c.commit()
    c.close()

    def _tables() -> list[str]:
        conn = sqlite3.connect(db)
        out = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")]
        conn.close()
        return out

    monkeypatch.setenv("OGW_DB_PATH", str(db))
    run(db, "e016", monkeypatch)
    assert "message_submission" in _tables()
    conn = sqlite3.connect(db)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(message_submission)")]
    ver = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    idx = [r[1] for r in conn.execute(
        "PRAGMA index_list(message_submission)") if r[2] == 0]  # 普通索引(unique=0)
    conn.close()
    assert cols == ["id", "session_id", "turn_no", "msg_uuid", "text",
                    "state", "detail", "submitted_at", "settled_at"]
    assert ver == "e016"
    assert set(idx) == {"ix_message_submission_session_id",
                        "ix_message_submission_state"}

    cfg = Config(str(SERVER_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(SERVER_ROOT / "migrations"))
    command.downgrade(cfg, "e015")  # 降级:对称删表
    assert "message_submission" not in _tables()
