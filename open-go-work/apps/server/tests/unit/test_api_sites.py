"""站点 API(ADR-013 Task A4):发布→列表→暂停→恢复→删除→登记页全流程。

最小 FastAPI app(仿 test_api_sessions,不 import main);SiteService 用
真实现 + FakeRunner(不碰 systemd),错误映射逐条验。
"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from config import Settings
from infrastructure.db import make_engine
from infrastructure.repositories import SqliteProjectStore
from modules.site.api.routes import router
from modules.site.application.site_service import SiteService
from modules.site.infrastructure.port_registry import SqlitePortRegistry
from modules.site.infrastructure.site_store import SqliteSiteStore


class FakeRunner:
    """SiteRunner 替身:启动即成,探活可控。"""

    def __init__(self) -> None:
        self.blocked_ports: set[int] = set()
        self.probe_ok = True

    def port_bindable(self, port: int, bind_ip: str = "0.0.0.0") -> bool:
        return port not in self.blocked_ports

    def start(self, site, *, cwd: str) -> None: ...

    def stop(self, site, *, cwd: str) -> None: ...

    def is_active(self, site, *, cwd: str) -> bool:
        return True

    def probe(self, site, *, cwd: str) -> bool:
        return self.probe_ok


@pytest.fixture()
def env(tmp_path: Path):
    engine = make_engine(f"sqlite:///{tmp_path}/t.db")
    projects = SqliteProjectStore(engine, work_root=tmp_path / "work")
    project = projects.create("wxid_t", "demo")
    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    app.state.projects = projects
    app.state.site_service = SiteService(
        projects=projects,
        site_stores=SqliteSiteStore.for_project,
        registry=SqlitePortRegistry(engine),
        runner=FakeRunner(),
    )
    client = TestClient(app, headers={"x-admin-key": "k"})
    return client, app.state, project


def _publish(client, pid: int, name: str, **over):
    body = {"name": name, "dir": ".", "cmd": f"run {name}"}
    body.update(over)
    return client.post(f"/api/projects/{pid}/sites", json=body)


def test_发布列表暂停恢复删除与登记页全流程(env):
    client, _st, project = env
    r = _publish(client, project.id, "web",
                 dir="repos/demo", cmd="node index.js")
    assert r.status_code == 200
    site = r.json()
    assert site["name"] == "web" and site["port"] == 4700
    assert site["status"] == "running" and site["probe_ok"] is True
    assert site["created_at"].endswith("+08:00")

    # 列表:字段齐全,项目过滤
    rows = client.get(f"/api/projects/{project.id}/sites").json()
    assert [s["name"] for s in rows] == ["web"]
    assert rows[0]["dir"] == "repos/demo" and rows[0]["cmd"] == "node index.js"

    # 暂停:状态 paused,端口保留登记
    r = client.post(f"/api/projects/{project.id}/sites/web/pause")
    assert r.status_code == 200 and r.json()["status"] == "paused"
    reg = client.get("/api/port-registry").json()
    assert reg[0]["port"] == 4700 and reg[0]["status"] == "paused"
    assert reg[0]["project_name"] == "demo"  # 登记页拼好项目名
    assert reg[0]["bind_ip"] == "0.0.0.0" and reg[0]["registered_at"].endswith("+08:00")

    # 恢复:同端口复活
    r = client.post(f"/api/projects/{project.id}/sites/web/resume")
    assert r.status_code == 200
    assert r.json()["status"] == "running" and r.json()["port"] == 4700

    # 手动探活:ok + site 带最新探活痕迹
    r = client.post(f"/api/projects/{project.id}/sites/web/probe")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and body["site"]["probe_ok"] is True

    # 删除:全链清——登记行同步消失(2026-12-04 双向真删,bug 修复)
    assert client.delete(f"/api/projects/{project.id}/sites/web").json() == {"ok": True}
    assert client.get(f"/api/projects/{project.id}/sites").json() == []
    assert client.get("/api/port-registry").json() == []
    assert client.delete("/api/port-registry/4700").status_code == 404  # 行已删
    assert client.delete("/api/port-registry/4799").status_code == 404  # 未登记


def test_全局删除_级联清项目级站点(env):
    """全局站点页删除 → 停进程 + 删项目声明 + 删登记行(双向同步)。"""
    client, _, project = env
    port = _publish(client, project.id, "web2").json()["port"]
    assert client.delete(f"/api/port-registry/{port}").json() == {"ok": True}
    assert client.get(f"/api/projects/{project.id}/sites").json() == []
    assert client.get("/api/port-registry").json() == []


def test_配额409_端口冲突409(env):
    client, st, project = env
    for i in range(3):
        assert _publish(client, project.id, f"site{i}").status_code == 200
    r = _publish(client, project.id, "site3")
    assert r.status_code == 409 and "配额" in r.json()["detail"]

    # 另一个项目抢同端口:409 且 occupied_by 指向占用者(4700 已被 site0 登记)
    other = st.projects.create("wxid_t", "other")
    r = _publish(client, other.id, "web", port=4700)
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert "4700" in detail and "site0" in detail


def test_段外端口422_未知站点404_未装配503(env):
    client, st, project = env
    assert _publish(client, project.id, "web", port=80).status_code == 422
    assert client.post(f"/api/projects/{project.id}/sites/ghost/pause").status_code == 404
    assert client.post(f"/api/projects/{project.id}/sites/ghost/resume").status_code == 404
    assert client.post(f"/api/projects/{project.id}/sites/ghost/probe").status_code == 404
    assert client.delete(f"/api/projects/{project.id}/sites/ghost").status_code == 404
    assert client.get("/api/projects/424242/sites").status_code == 404

    # 未装配:单测 app 常见形态,503 而非裸 500
    st.site_service = None
    r = client.get(f"/api/projects/{project.id}/sites")
    assert r.status_code == 503


def test_启动失败422_声明保留(env):
    client, st, project = env
    runner = st.site_service._runner
    runner.probe_ok = False  # 启动后探活不通 → 回滚 failed → 422
    r = _publish(client, project.id, "bad", port=4703)
    assert r.status_code == 422 and "探活" in r.json()["detail"]
    rows = client.get(f"/api/projects/{project.id}/sites").json()
    assert rows[0]["status"] == "failed"  # 声明保留可查因
