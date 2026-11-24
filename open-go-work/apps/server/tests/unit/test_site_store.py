"""双层存储(ADR-013):项目级 sites/site.db + 平台级 port_registry。

项目库按 §0 契约给 SiteService 消费;port_registry 是发布仲裁两查的第一查。
"""
from __future__ import annotations

from pathlib import Path

from domain.site import PortEntry, Site
from infrastructure.db import make_engine
from modules.site.infrastructure.port_registry import SqlitePortRegistry
from modules.site.infrastructure.site_store import SqliteSiteStore


def _site(**over) -> Site:
    base = dict(
        id=0, project_id=1, name="web", dir=".", cmd="node index.js",
        port=None, status="registered", created_at="", updated_at="",
        last_probe_at="", probe_ok=None,
    )
    base.update(over)
    return Site(**base)


# ---- 项目级 sites/site.db ----

def test_for_project_建库落项目sites目录(tmp_path: Path):
    SqliteSiteStore.for_project(str(tmp_path / "p1"))
    assert (tmp_path / "p1" / "sites" / "site.db").is_file()


def test_声明upsert往返_更新保created_at(tmp_path: Path):
    store = SqliteSiteStore.for_project(tmp_path)
    s = store.upsert(_site(name="web", port=4701))
    assert s.id is not None
    # 时区纪律:时间戳出 ISO 带 +08:00(AI 程序直读 site.db 也能看懂)
    assert s.created_at.endswith("+08:00") and s.updated_at.endswith("+08:00")
    got = store.get(1, "web")
    assert got is not None and got.port == 4701 and got.status == "registered"

    s2 = store.upsert(_site(name="web", cmd="python -m http.server 4701",
                            port=4701, status="running"))
    assert s2.id == s.id  # 同名即更新,不是新行
    assert s2.created_at == s.created_at  # created_at 不随更新漂移
    assert s2.cmd.startswith("python")
    assert store.get(1, "web") is not None and store.get(1, "web").status == "running"


def test_list_of按项目过滤_set_status_set_probe(tmp_path: Path):
    store = SqliteSiteStore.for_project(tmp_path)
    store.upsert(_site(project_id=1, name="web"))
    store.upsert(_site(project_id=1, name="api"))
    store.upsert(_site(project_id=2, name="other"))
    assert [s.name for s in store.list_of(1)] == ["api", "web"]  # 名字序,项目过滤

    st = store.set_status(1, "web", "paused")
    assert st is not None and st.status == "paused"
    assert store.set_status(1, "ghost", "paused") is None

    pr = store.set_probe(1, "api", ok=True)
    assert pr.probe_ok is True and pr.last_probe_at.endswith("+08:00")
    assert store.get(1, "api").probe_ok is True
    assert store.set_probe(1, "ghost", ok=False) is None


def test_声明delete(tmp_path: Path):
    store = SqliteSiteStore.for_project(tmp_path)
    store.upsert(_site(name="web"))
    assert store.delete(1, "web") is True
    assert store.get(1, "web") is None
    assert store.delete(1, "web") is False  # 幂等 False


# ---- 平台级 port_registry ----

def test_端口登记_register冲突False_release后可再登记(tmp_path: Path):
    reg = SqlitePortRegistry(make_engine(f"sqlite:///{tmp_path}/t.db"))
    assert reg.register(4700, project_id=1, site_name="web") is True
    entry = reg.lookup(4700)
    assert entry is not None
    assert (entry.project_id, entry.site_name, entry.bind_ip) == (1, "web", "0.0.0.0")
    assert entry.status == "running"
    assert reg.register(4700, project_id=2, site_name="api") is False  # 冲突:占用者保留
    assert reg.register(4701, project_id=2, site_name="api") is True

    assert reg.release(4700) is True  # 手动释放:行留档(status=released),审计可溯
    assert reg.lookup(4700).status == "released"
    assert reg.register(4700, project_id=3, site_name="new") is True  # 释放后可再登记
    assert reg.release(9999) is False  # 未登记端口释放 False


def test_端口登记_探活回写与清单(tmp_path: Path):
    reg = SqlitePortRegistry(make_engine(f"sqlite:///{tmp_path}/t.db"))
    reg.register(4700, 1, "web")
    reg.set_probe(4700, ok=True)
    assert reg.set_status(4700, "paused") is True
    assert reg.set_status(8888, "paused") is False
    rows = reg.list_all()
    assert len(rows) == 1
    r = rows[0]
    assert isinstance(r, PortEntry)
    assert r.status == "paused" and r.probe_ok is True
    assert r.registered_at.endswith("+08:00") and r.last_probe_at.endswith("+08:00")
