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
