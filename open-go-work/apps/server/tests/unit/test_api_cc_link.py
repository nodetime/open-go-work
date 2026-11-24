"""cc-link 端点:前端 5s 轮询的轻查询,纯内存读池。"""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import router
from config import Settings
from infrastructure.claude_runner import ClaudeCliRunner, _PooledSession


def _client(monkeypatch):
    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    runner = ClaudeCliRunner(Settings(_env_file=None))
    app.state.claude = runner
    return TestClient(app, headers={"x-admin-key": "k"}), runner


def test_cc_link_缺参422_不在池冷启动(monkeypatch):
    c, _ = _client(monkeypatch)
    assert c.get("/api/cc-link").status_code == 422
    assert c.get("/api/cc-link?cc=别的").json() == \
        {"alive": False, "busy": False, "idle_sec": 0}


def test_cc_link_池中会话如实报(monkeypatch):
    c, runner = _client(monkeypatch)
    runner._pool["sid-1"] = _PooledSession("sid-1", ("fp",), None)  # proc 不被 pool_link 触碰
    r = c.get("/api/cc-link?cc=sid-1").json()
    assert r["alive"] is True and r["busy"] is False and r["idle_sec"] >= 0
