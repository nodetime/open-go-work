"""项目观测开关 API:Langfuse 离线优雅降级、开启全链(建项目+发key+写env)、幂等。"""
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import router
from config import Settings
from infrastructure.db import make_engine
from infrastructure.repositories import SqliteProjectStore
import infrastructure.cred_store as cs


class FakeLangfuse:
    """LangfuseAdmin 替身:可编程在线/离线,记录建项目/发key调用。"""

    def __init__(self, online: bool = True) -> None:
        self.online = online
        self.created: list[str] = []
        self.keys: dict[str, tuple[str, str]] = {}
        self.deleted: list[str] = []

    def probe(self) -> bool:
        return self.online

    def create_project(self, name: str) -> str:
        self.created.append(name)
        return f"lf-{len(self.created)}"

    def create_api_key(self, project_id: str) -> tuple[str, str]:
        self.keys[project_id] = (f"pk-{project_id}", f"sk-{project_id}")
        return self.keys[project_id]

    def delete_project(self, project_id: str) -> bool:
        self.deleted.append(project_id)
        return True


@pytest.fixture()
def env(tmp_path: Path, monkeypatch):
    engine = make_engine(f"sqlite:///{tmp_path}/t.db")
    projects = SqliteProjectStore(engine, work_root=tmp_path)
    p = projects.create("sx", "测试项目")
    monkeypatch.setattr(cs, "_path", lambda: tmp_path / "creds.json")
    lf = FakeLangfuse()
    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(_env_file=None, admin_key="k",
                                  langfuse_base_url="http://lf",
                                  langfuse_collector_project_id="col-9")
    app.state.projects = projects
    app.state.langfuse = lf
    from infrastructure.claude_runner import write_observability_env
    app.state.creds = cs  # 组装根注入的是模块本身(函数风格)
    app.state.write_obs_env = write_observability_env
    client = TestClient(app, headers={"x-admin-key": "k"})
    return client, projects, p, lf, tmp_path


def test_GET状态_离线可用性如实(env):
    client, _projects, p, lf, _ = env
    lf.online = False
    b = client.get(f"/api/projects/{p.id}/observability").json()
    assert b["available"] is False and b["enabled"] is False


def test_开启_离线409_在线写归因注入(env):
    client, projects, p, lf, _ = env
    lf.online = False
    r = client.post(f"/api/projects/{p.id}/observability",
                    json={"enabled": True})
    assert r.status_code == 409  # 离线:提示而非炸

    lf.online = True
    r = client.post(f"/api/projects/{p.id}/observability",
                    json={"enabled": True})
    assert r.status_code == 200, r.text
    assert lf.created == []  # Pilot 基座:不再建 Langfuse 项目
    np = projects.get_of(p.id)
    assert np.observability_enabled and np.langfuse_project_id is None
    import json as j
    s = j.loads((Path(p.cwd) / ".claude" / "settings.json").read_text())
    # 归因注入:该项目的 span 打 wxrot.project 标;直打旧键全无
    assert f"wxrot.project={p.id}" in s["env"]["LOONGSUITE_PILOT_SPAN_ATTRIBUTES"]
    assert "OTEL_EXPORTER_OTLP_PROTOCOL" not in s["env"]
    assert "CLAUDE_CODE_ENABLE_TELEMETRY" not in s["env"]
    # 状态返回指向集中 collector 项目
    assert r.json()["langfuse_project"] == "wxrot-collector"
    assert r.json()["url"].endswith("/project/col-9/traces")
    assert "LANGFUSE_PUBLIC_KEY" not in s["env"]


def test_开启幂等_重复开不炸(env):
    client, projects, p, lf, _ = env
    for _ in range(2):
        client.post(f"/api/projects/{p.id}/observability",
                    json={"enabled": True})
    assert lf.created == []  # 幂等:基座机器级,重复开不建远端


def test_关闭_写禁上报键(env):
    client, projects, p, lf, _ = env
    client.post(f"/api/projects/{p.id}/observability", json={"enabled": True})
    r = client.post(f"/api/projects/{p.id}/observability", json={"enabled": False})
    assert r.json()["enabled"] is False and r.json()["langfuse_project"] is None
    np = projects.get_of(p.id)
    assert np.observability_enabled is False
    import json as j
    s = j.loads((Path(p.cwd) / ".claude" / "settings.json").read_text())
    # 关 = 该项目进程禁上报(实测:hook 链读到即静默不采集)
    assert s["env"]["LOONGSUITE_PILOT_ENABLED"] == "0"
    assert "LOONGSUITE_PILOT_SPAN_ATTRIBUTES" not in s["env"]


def test_一键删除_清env与开关_无锚不碰远端(env):
    client, projects, p, lf, _ = env
    lf.online = False
    assert client.delete(f"/api/projects/{p.id}/observability").status_code == 409

    lf.online = True
    client.post(f"/api/projects/{p.id}/observability", json={"enabled": True})
    r = client.delete(f"/api/projects/{p.id}/observability")
    assert r.status_code == 200, r.text
    assert lf.deleted == []  # Pilot 基座下无远端项目锚,不碰 Langfuse
    np = projects.get_of(p.id)
    assert np.observability_enabled is False
    assert np.langfuse_project_id is None
    import json as j
    s = j.loads((Path(p.cwd) / ".claude" / "settings.json").read_text())
    assert s["env"]["LOONGSUITE_PILOT_ENABLED"] == "0"  # 删除 = 禁上报
    assert "LOONGSUITE_PILOT_SPAN_ATTRIBUTES" not in s["env"]
    assert r.json()["langfuse_project"] is None
