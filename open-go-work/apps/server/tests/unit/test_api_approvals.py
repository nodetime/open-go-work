"""approvals API:前端裁决口(admin key)+ 桥内部口(X-Bridge-Token)。

内部口是桥(CC 子进程)的唯一入口:token 错 401;long-poll 等裁决,
窗口尽自动 deny(降级链)。前端口与全站同鉴权。
"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import router
from application.approval_service import ApprovalService
from config import Settings


def _app(window: float = 110.0):
    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    app.state.approvals = ApprovalService(window_sec=window)
    app.state.bridge_token = "br1dge"
    return TestClient(app, headers={"x-admin-key": "k"})


def _post_approve(c: TestClient, tool="Write", inp=None) -> int:
    r = c.post("/api/internal/approvals",
               headers={"X-Bridge-Token": "br1dge"},
               json={"tool_name": tool, "input": inp or {"file_path": "/tmp/a"}})
    assert r.status_code == 200
    return r.json()["id"]


def test_桥提交_前端可见_裁决回桥():
    c = _app()
    aid = _post_approve(c, "ExitPlanMode", {"plan": "# 计划"})
    items = c.get("/api/approvals").json()["approvals"]
    assert items[0]["kind"] == "plan" and items[0]["status"] == "pending"
    r = c.post(f"/api/approvals/{aid}/decide", json={"verdict": "allow"})
    assert r.status_code == 200 and r.json()["status"] == "approved"
    v = c.get(f"/api/internal/approvals/{aid}/verdict?wait=1",
              headers={"X-Bridge-Token": "br1dge"}).json()
    assert v["behavior"] == "allow"


def test_桥token错_401():
    c = _app()
    r = c.post("/api/internal/approvals", headers={"X-Bridge-Token": "wrong"},
               json={"tool_name": "Write", "input": {}})
    assert r.status_code == 401
    assert c.get("/api/internal/approvals/1/verdict",
                 headers={"X-Bridge-Token": "wrong"}).status_code == 401


def test_前端口要admin_key():
    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    app.state.approvals = ApprovalService()
    app.state.bridge_token = "br1dge"
    c = TestClient(app)  # 无 key
    assert c.get("/api/approvals").status_code == 401


def test_重复裁决409_不存在404():
    c = _app()
    aid = _post_approve(c)
    assert c.post(f"/api/approvals/{aid}/decide", json={"verdict": "deny"}).status_code == 200
    assert c.post(f"/api/approvals/{aid}/decide", json={"verdict": "deny"}).status_code == 409
    assert c.post("/api/approvals/999/decide", json={"verdict": "deny"}).status_code == 404


def test_桥等待超时_自动deny():
    c = _app(window=0.05)
    aid = _post_approve(c)
    v = c.get(f"/api/internal/approvals/{aid}/verdict?wait=1",
              headers={"X-Bridge-Token": "br1dge"}).json()
    assert v["behavior"] == "deny" and "未响应" in v["message"]


def test_非法verdict_422():
    c = _app()
    aid = _post_approve(c)
    assert c.post(f"/api/approvals/{aid}/decide",
                  json={"verdict": "允许"}).status_code == 422


def test_mcp清单_健康与降级(tmp_path):
    """设置页数据口:桥配置齐全 → healthy;缺配置 → degraded 不炸。"""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from application.approval_service import ApprovalService
    from config import Settings
    from modules.mcp.api.routes import router
    from modules.mcp.infrastructure.approve_bridge import ensure_files

    for cfg_dir, want in ((tmp_path / "a", "degraded"), (tmp_path / "b", "degraded")):
        app = FastAPI()
        app.include_router(router)
        settings = Settings(
            _env_file=None, admin_key="k",
            approval_mcp_config=cfg_dir / "approve-mcp.json")
        app.state.settings = settings
        app.state.approvals = ApprovalService()
        client = TestClient(app, headers={"x-admin-key": "k"})
        d = client.get("/api/mcp").json()
        assert d["servers"][0]["name"] == "pilot"
        assert d["servers"][0]["status"] == want, (cfg_dir, d)
        assert d["servers"][0]["tools"][0]["name"] == "approve"
        assert isinstance(d["recent"], list)
        if want == "healthy":
            ensure_files(cfg_dir, port=8300)  # a 目录现配齐后再验 healthy
            d2 = client.get("/api/mcp").json()
            assert d2["servers"][0]["status"] == "healthy"


# ---------------- ADR-016 D2:桥提交带会话 → 反查归属(500 回归防线)
class _Sess:
    def __init__(self, pid: int) -> None:
        self.project_id = pid

    def find_by_cc_session(self, cc_sid: str):
        class _CS:
            pass
        cs = _CS()
        cs.project_id = self.project_id
        return cs


class _ProjStore:
    def __init__(self, sender: str) -> None:
        self._sender = sender

    def get(self, pid: int):  # 与 SqliteProjectStore.get 同形
        class _P:
            pass
        p = _P()
        p.sender = self._sender if pid == 7 else None
        return p if pid == 7 else None


def test_桥提交带会话_反查归属入条目():
    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    app.state.approvals = ApprovalService()
    app.state.bridge_token = "br1dge"
    app.state.sessions = _Sess(7)
    app.state.projects = _ProjStore("u-e2e")
    c = TestClient(app, headers={"x-admin-key": "k"})
    r = c.post("/api/internal/approvals",
               headers={"X-Bridge-Token": "br1dge"},
               json={"tool_name": "AskUserQuestion",
                     "input": {"questions": [{"question": "Q?", "options": []}]},
                     "session_id": "sid-x"})
    assert r.status_code == 200  # 反查路径不炸(08:31 实弹 500 的回归防线)
    a = app.state.approvals.list("sid-x")[0]
    assert a["project_id"] == 7 and a["sender"] == "u-e2e"


def test_桥提交空会话_全局条目不反查():
    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    app.state.approvals = ApprovalService()
    app.state.bridge_token = "br1dge"
    app.state.sessions = _Sess(7)  # 故意不齐 projects:空 sid 不应触碰反查
    c = TestClient(app, headers={"x-admin-key": "k"})
    r = c.post("/api/internal/approvals",
               headers={"X-Bridge-Token": "br1dge"},
               json={"tool_name": "Write", "input": {}, "session_id": ""})
    assert r.status_code == 200
    assert app.state.approvals.list()[0]["project_id"] is None
