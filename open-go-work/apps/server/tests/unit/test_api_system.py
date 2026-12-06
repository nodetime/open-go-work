"""系统运维端点用例:体检(只读)与一键重启(服务/网关)。

重启自身的红线:app 重启必须经 systemd-run 独立 unit 延迟执行(直接
systemctl restart 会杀掉处理请求的进程自己,响应都回不去——发版同款
教训);用例以注入的 runner 断言命令形状,不真执行。"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import router
from config import Settings
from infrastructure.db import make_engine
from infrastructure.repositories import (
    SqliteProjectStore,
    SqliteSessionStore,
)


@pytest.fixture()
def env(tmp_path: Path):
    """同 test_api_sessions 的装配(本文件用不到 CC,装配最小够用)。"""
    engine = make_engine(f"sqlite:///{tmp_path}/t.db")
    projects = SqliteProjectStore(engine, work_root=tmp_path / "work")
    projects.create("wxid_t", "demo")
    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(
        _env_file=None, admin_key="k", claude_model="m", vision_model="v")
    app.state.projects = projects
    app.state.sessions = SqliteSessionStore(engine)
    calls: list[list[str]] = []
    app.state.sysops_runner = lambda argv: calls.append(argv) or 0
    with TestClient(app, headers={"x-admin-key": "k"}) as client:
        yield client, app.state, calls


def test_体检_只读返回各组件状态(env):
    client, _, _ = env
    r = client.get("/api/system/doctor")
    assert r.status_code == 200
    d = r.json()
    items = {i["name"]: i for i in d["items"]}
    # 必查项:服务自身(活着才答)、数据目录、node、claude CLI
    assert items["服务自身"]["ok"] is True
    assert "数据目录" in items and "claude CLI" in items and "node" in items
    # 每项都带 ok 与 detail(界面直接渲染)
    for i in d["items"]:
        assert isinstance(i["ok"], bool) and "detail" in i


def test_重启网关_直接docker_restart(env):
    client, _, calls = env
    r = client.post("/api/system/restart", json={"targets": ["gateway"]})
    assert r.status_code == 200
    assert any("docker" in " ".join(c) and "ogw-litellm" in " ".join(c) for c in calls)


def test_重启服务_必须走独立unit且延迟(env):
    """红线用例:命令里出现 systemctl restart 的,必须包在 systemd-run 里
    且带 sleep 延迟——否则实现回归成自杀式重启,这条会红。"""
    client, _, calls = env
    r = client.post("/api/system/restart", json={"targets": ["app"]})
    assert r.status_code == 200
    assert r.json()["app"]["delayed"] is True
    joined = [" ".join(c) for c in calls]
    assert any("systemd-run" in j and "systemctl" in j and "restart" in j for j in joined), joined


def test_有在途任务_默认拒绝重启服务_强参才放行(env):
    client, st, _ = env

    class _Busy:
        def snapshot(self):
            return [{"running": True, "label": "长任务"}]

    st.im_lanes = _Busy()
    r = client.post("/api/system/restart", json={"targets": ["app"]})
    assert r.status_code == 409
    r2 = client.post("/api/system/restart", json={"targets": ["app"], "force": True})
    assert r2.status_code == 200


# ---- 去环境硬绑定(2026-12-07):重启策略/网关容器名/探针地址均走配置 ----
def _with_settings(st, **overrides) -> None:
    st.settings = Settings(
        _env_file=None, admin_key="k", claude_model="m", vision_model="v", **overrides)


def test_should_restart_via_detached_delayed_command_when_restart_cmd_configured(env):
    """非 systemd 托管(本地 ./ogw):重启命令必须 setsid 脱离应用进程组且延迟,
    否则被重启的应用会连同重启器一起被杀(与 systemd-run 红线同一原因)。"""
    client, st, calls = env
    _with_settings(st, restart_cmd="python3 ogw.py restart")
    r = client.post("/api/system/restart", json={"targets": ["app"]})
    assert r.status_code == 200
    assert r.json()["app"]["delayed"] is True
    joined = [" ".join(c) for c in calls]
    detached = [j for j in joined if "setsid" in j and "sleep" in j]
    assert any("python3 ogw.py restart" in j for j in detached), joined
    assert not any("systemd-run" in j for j in joined)


def test_should_restart_configured_unit_when_systemd_unit_overridden(env):
    client, st, calls = env
    _with_settings(st, systemd_unit="my-ogw")
    client.post("/api/system/restart", json={"targets": ["app"]})
    assert any("systemctl --user restart my-ogw" in " ".join(c) for c in calls)


def test_should_restart_configured_container_when_gateway_container_overridden(env):
    client, st, calls = env
    _with_settings(st, gateway_container="my-gw")
    client.post("/api/system/restart", json={"targets": ["gateway"]})
    assert ["docker", "restart", "my-gw"] in calls


def test_should_probe_configured_gateway_url_when_doctor_runs(env):
    """探针地址来自网关配置(external URL / local 端口),不写死 127.0.0.1:4000。"""
    client, st, _ = env

    class _Gateway:
        def base_url(self) -> str:
            return "http://127.0.0.1:9"  # discard 端口:必不可达,只验地址取自配置

    st.gateway = _Gateway()
    items = {i["name"]: i for i in client.get("/api/system/doctor").json()["items"]}
    assert "127.0.0.1:9" in items["网关探针"]["detail"]
