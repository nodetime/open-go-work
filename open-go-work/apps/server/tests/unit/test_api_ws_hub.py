"""全局枢纽 WS(/ws/hub,2026-12-11 网络 20 倍)用例:首条消息鉴权、
首拍推通知、指纹变化才推(uptime 不触发)、断开收口零泄漏。
推送不带数据——内容由前端收到通知后 HTTP 拉(同构复用),这里只测通知。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from api import routes
from api.routes import router
from config import Settings
from infrastructure.db import make_engine
from infrastructure.repositories import (
    SqliteMessageLedger,
    SqliteProjectStore,
    SqliteSessionStore,
)


class FakeBridge:
    """桥 fake:状态可变(stats 计数),uptime 单调——指纹必须排除它。"""

    def __init__(self) -> None:
        self.state = "running"
        self.stats = {"received": 0}
        self.started_at = 0.0
        self.bound = True

    def status(self) -> dict:
        return {
            "state": self.state,
            "logged_in": True,
            "qrcode_url": None,
            "last_error": None,
            "last_message_at": None,
            "stats": dict(self.stats),
            "queue_size": 0,
            "uptime_sec": 12345.6,  # 单调字段:不得触发推送
        }


class FakeLanes:
    def __init__(self) -> None:
        self._running: list[dict] = []

    def snapshot(self) -> list[dict]:
        return list(self._running)


class FakeApprovals:
    def __init__(self) -> None:
        self._items: list[dict] = []

    def list(self, session_id: str | None = None) -> list[dict]:
        return list(self._items)

    def add(self, item: dict) -> None:
        self._items.append(item)


def _auth(key: str = "k") -> str:
    return json.dumps({"type": "auth", "key": key})


@pytest.fixture()
def hub_env(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(routes, "HUB_TICK_SEC", 0.02)
    engine = make_engine(f"sqlite:///{tmp_path}/t.db")
    projects = SqliteProjectStore(engine, work_root=tmp_path / "work")
    projects.create("wxid_t", "demo")
    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    app.state.projects = projects
    app.state.sessions = SqliteSessionStore(engine)
    app.state.ledger = SqliteMessageLedger(engine)
    app.state.bridge = FakeBridge()
    app.state.im_lanes = FakeLanes()
    app.state.approvals = FakeApprovals()
    client = TestClient(app, headers={"x-admin-key": "k"})
    return client, app.state


def test_鉴权失败即拒(hub_env):
    client, _st = hub_env
    with client.websocket_connect("/ws/hub") as ws:
        ws.send_text(_auth(key="bad"))
        assert json.loads(ws.receive_text()) == {"type": "error", "detail": "unauthorized"}
        with pytest.raises(WebSocketDisconnect) as ei:
            ws.receive_text()
        assert ei.value.code == 1008


def test_首拍推通知_指纹不变不再推(hub_env):
    """连上即一拍 {"type":"hub"};指纹无变化时静默(ping 之外无消息)。"""
    client, _st = hub_env
    import threading
    got: list[str] = []
    with client.websocket_connect("/ws/hub") as ws:
        ws.send_text(_auth())
        assert json.loads(ws.receive_text()) == {"type": "hub"}

        def drain() -> None:
            try:
                while True:
                    got.append(ws.receive_text())
            except Exception:
                return

        t = threading.Thread(target=drain, daemon=True)
        t.start()
        import time as _t
        _t.sleep(0.12)  # 6 个 tick 的静默窗
    assert got == [], f"指纹无变化不应推送,却收到 {got}"


def test_状态变化即推_审批入队触发(hub_env):
    """approvals 新增一条:两拍内必须推 hub 通知。"""
    client, st = hub_env
    import threading
    import time as _t
    got: list[str] = []
    with client.websocket_connect("/ws/hub") as ws:
        ws.send_text(_auth())
        assert json.loads(ws.receive_text()) == {"type": "hub"}

        def drain() -> None:
            try:
                while True:
                    got.append(ws.receive_text())
            except Exception:
                return

        t = threading.Thread(target=drain, daemon=True)
        t.start()
        _t.sleep(0.05)
        st.approvals.add({"id": 1, "kind": "ask"})
        _t.sleep(0.12)
    hubs = [g for g in got if json.loads(g).get("type") == "hub"]
    assert len(hubs) == 1, got


def test_断开收口_tick归零(hub_env):
    client, _st = hub_env
    with client.websocket_connect("/ws/hub") as ws:
        ws.send_text(_auth())
        assert json.loads(ws.receive_text()) == {"type": "hub"}
    # with 退出即断开;给收口一拍
    import time as _t
    _t.sleep(0.1)
    assert routes._hub_live_ticks == 0
