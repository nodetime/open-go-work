"""项目观测开关 API:Langfuse 离线优雅降级、开启全链(建项目+发key+写env)、幂等。"""
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import infrastructure.cred_store as cs
from api.routes import router
from config import Settings
from infrastructure.db import make_engine
from infrastructure.repositories import SqliteProjectStore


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
                                  langfuse_base_url="http://lf")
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


def test_开启_离线409_在线全链(env):
    client, projects, p, lf, _ = env
    lf.online = False
    r = client.post(f"/api/projects/{p.id}/observability",
                    json={"enabled": True})
    assert r.status_code == 409  # 离线:提示而非炸

    lf.online = True
    r = client.post(f"/api/projects/{p.id}/observability",
                    json={"enabled": True})
    assert r.status_code == 200, r.text
    assert lf.created == [f"{p.id} · {p.name}"]  # 建项目名 = id · 名称
    np = projects.get_of(p.id)
    assert np.observability_enabled and np.langfuse_project_id == "lf-1"
    # 密钥入凭证中心 + 项目 settings env 段写入(原生 OTLP,无 hook 键)
    assert cs.read_credential(f"langfuse:{p.id}:pk") == "pk-lf-1"
    import json as j
    s = j.loads((Path(p.cwd) / ".claude" / "settings.json").read_text())
    assert "TRACE_TO_LANGFUSE" not in s["env"]
    # 原生 OTLP 直打配置(json 协议+鉴权头);hook 已下,无 LANGFUSE_* 残留
    assert s["env"]["OTEL_EXPORTER_OTLP_PROTOCOL"] == "http/json"
    assert s["env"]["OTEL_EXPORTER_OTLP_ENDPOINT"] == "http://lf/api/public/otel"
    assert "authorization=Basic " in s["env"]["OTEL_EXPORTER_OTLP_HEADERS"]
    assert s["env"]["CLAUDE_CODE_ENABLE_TELEMETRY"] == "1"
    assert "LANGFUSE_PUBLIC_KEY" not in s["env"]


def test_开启幂等_已有锚不重建(env):
    client, _projects, p, lf, _ = env
    for _ in range(2):
        client.post(f"/api/projects/{p.id}/observability",
                    json={"enabled": True})
    assert len(lf.created) == 1  # 二开不再建项目


def test_关闭_撤env段_保留Langfuse项目(env):
    client, projects, p, _lf, _ = env
    client.post(f"/api/projects/{p.id}/observability", json={"enabled": True})
    client.post(f"/api/projects/{p.id}/observability", json={"enabled": False})
    np = projects.get_of(p.id)
    assert np.observability_enabled is False
    assert np.langfuse_project_id == "lf-1"  # 锚保留,数据不删
    import json as j
    s = j.loads((Path(p.cwd) / ".claude" / "settings.json").read_text())
    assert "LANGFUSE_PUBLIC_KEY" not in s.get("env", {})


def test_一键删除_全链清除_重开重建(env):
    client, projects, p, lf, _ = env
    lf.online = False
    assert client.delete(f"/api/projects/{p.id}/observability").status_code == 409

    lf.online = True
    client.post(f"/api/projects/{p.id}/observability", json={"enabled": True})
    r = client.delete(f"/api/projects/{p.id}/observability")
    assert r.status_code == 200, r.text
    assert lf.deleted == ["lf-1"]  # 远端项目删了
    assert cs.read_credential(f"langfuse:{p.id}:pk") == ""  # 密钥清了
    np = projects.get_of(p.id)
    assert np.observability_enabled is False
    assert np.langfuse_project_id is None  # 锚清零
    import json as j
    s = j.loads((Path(p.cwd) / ".claude" / "settings.json").read_text())
    assert "LANGFUSE_PUBLIC_KEY" not in s.get("env", {})
    assert r.json()["langfuse_project"] is None

    # 重开:锚已清 → 建全新项目(修复"已存在"半失败的路径)
    client.post(f"/api/projects/{p.id}/observability", json={"enabled": True})
    assert len(lf.created) == 2
    np = projects.get_of(p.id)
    assert np.langfuse_project_id == "lf-2"
