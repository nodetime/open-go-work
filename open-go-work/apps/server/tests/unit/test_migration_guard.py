"""合并云端主干后迁移编号顺延(e020-e023 -> e022-e025)的无损升级保障。

按旧编号跑过本分支迁移的库,alembic_version 停在 e020-e023,但 project 表没有主干
e020/e021 才加的 slug/tenant 列;不修复就会跳过主干迁移、之后查项目缺列。
"""
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from infrastructure.migration_guard import repair_renumbered_chain

SERVER_ROOT = Path(__file__).resolve().parents[2]

LEGACY_PROJECT_DDL = (
    "CREATE TABLE project (id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " sender VARCHAR(64) NOT NULL, name VARCHAR(32) NOT NULL, cwd VARCHAR(256) NOT NULL,"
    " executor VARCHAR(16) NOT NULL, current_session_id INTEGER, langfuse_project_id VARCHAR(64),"
    " observability_enabled INTEGER NOT NULL DEFAULT 0, created_at DATETIME NOT NULL,"
    " node_id INTEGER, UNIQUE (sender, name))"
)


def _cfg(db: Path, monkeypatch: pytest.MonkeyPatch) -> Config:
    monkeypatch.setenv("OGW_DB_PATH", str(db))
    cfg = Config(str(SERVER_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(SERVER_ROOT / "migrations"))
    return cfg


def _legacy_numbered_db(db: Path, version: str) -> sa.Engine:
    """旧编号库:表按最新 ORM 建好(模拟启动 create_all),project 还原成无 slug/tenant 旧形态。"""
    import infrastructure.repositories  # noqa: F401 -- 注册全部 Row
    from infrastructure.db_base import Base

    engine = sa.create_engine(f"sqlite:///{db}")
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(sa.text("DROP TABLE project"))
        conn.execute(sa.text(LEGACY_PROJECT_DDL))
        conn.execute(sa.text(
            "INSERT INTO project (sender, name, cwd, executor, created_at) VALUES"
            " ('wxid_a', '默认', '/w/a', 'local', CURRENT_TIMESTAMP)"))
        conn.execute(sa.text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
        conn.execute(sa.text("INSERT INTO alembic_version VALUES (:v)"), {"v": version})
    return engine


@pytest.mark.parametrize("version", ["e020", "e022", "e023"])
def test_should_repair_and_upgrade_when_db_was_stamped_with_old_numbering(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: str
) -> None:
    engine = _legacy_numbered_db(tmp_path / "old.sqlite", version)
    cfg = _cfg(tmp_path / "old.sqlite", monkeypatch)

    assert repair_renumbered_chain(engine, cfg) is True
    command.upgrade(cfg, "head")

    with engine.begin() as conn:
        row = conn.execute(sa.text(
            "SELECT name, slug, tenant_id FROM project")).one()
        head = conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar_one()
    assert row[0] == "默认" and row[1].startswith("p-") and row[2] is not None
    assert head == "e025"


def test_should_leave_db_alone_when_project_table_already_has_slug(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import infrastructure.repositories  # noqa: F401
    from infrastructure.db_base import Base

    db = tmp_path / "new.sqlite"
    engine = sa.create_engine(f"sqlite:///{db}")
    Base.metadata.create_all(engine)
    cfg = _cfg(db, monkeypatch)
    command.stamp(cfg, "e023")  # 新编号下的 e023 = machines,库形态本就是最新
    assert repair_renumbered_chain(engine, cfg) is False
    with engine.begin() as conn:
        stamped = conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar_one()
    assert stamped == "e023"


def test_should_downgrade_to_e019_when_projects_have_no_sender(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Web 新建项目 sender 为 NULL:回滚到 e019 要把 sender 恢复成 NOT NULL,不能因此炸。"""
    import infrastructure.repositories  # noqa: F401
    from infrastructure.db_base import Base

    db = tmp_path / "down.sqlite"
    engine = sa.create_engine(f"sqlite:///{db}")
    Base.metadata.create_all(engine)
    cfg = _cfg(db, monkeypatch)
    command.stamp(cfg, "head")
    with engine.begin() as conn:
        conn.execute(sa.text(
            "INSERT INTO project (sender, name, cwd, executor, created_at, slug) VALUES"
            " (NULL, 'a', '/w/a', 'local', CURRENT_TIMESTAMP, 'a'),"
            " (NULL, 'a', '/w/b', 'local', CURRENT_TIMESTAMP, 'b')"))
    command.downgrade(cfg, "e019")
    with engine.begin() as conn:
        senders = [r[0] for r in conn.execute(sa.text("SELECT sender FROM project ORDER BY id"))]
    assert all(senders) and len(set(senders)) == 2


def test_should_have_tenant_index_when_upgrading_from_e019(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "idx.sqlite"
    engine = sa.create_engine(f"sqlite:///{db}")
    with engine.begin() as conn:
        conn.execute(sa.text(LEGACY_PROJECT_DDL.replace("node_id INTEGER, ", "")))
    cfg = _cfg(db, monkeypatch)
    command.stamp(cfg, "e019")
    command.upgrade(cfg, "head")
    names = {i["name"] for i in sa.inspect(engine).get_indexes("project")}
    assert "ix_project_tenant_id" in names
