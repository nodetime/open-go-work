"""e008 迁移:旧 project_session 归位 chat_session、cwd 绝对化、env 种子停用。"""
import os
from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.config import Config

SERVER_ROOT = Path(__file__).resolve().parents[2]


def run(db: Path, rev: str) -> None:
    os.environ["WXROT_DB_PATH"] = str(db)  # migrations/env.py 从 Settings 取库地址
    cfg = Config(str(SERVER_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(SERVER_ROOT / "migrations"))
    command.upgrade(cfg, rev)


def test_旧会话归位与cwd修正与种子(tmp_path, monkeypatch):
    monkeypatch.setenv("WXROT_VISION_MODEL", "glm-5.3-flash")
    db = tmp_path / "db.sqlite"
    run(db, "e006")  # 先到项目制,造旧数据
    eng = sa.create_engine(f"sqlite:///{db}")
    with eng.begin() as c:
        c.execute(sa.text(
            "INSERT INTO project (sender,name,cwd,executor,created_at) "
            "VALUES ('u1','默认','..','local',CURRENT_TIMESTAMP)"))
        c.execute(sa.text(
            "INSERT INTO project_session (project_id,session_id,updated_at) "
            "VALUES (1,'old-sid',CURRENT_TIMESTAMP)"))
    run(db, "e008")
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
