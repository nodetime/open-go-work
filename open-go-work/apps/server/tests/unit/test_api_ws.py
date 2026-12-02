"""P2 WS 推送用例(/ws/events,2026-12-03):首条消息鉴权、首拍推全量、
变化才推(新事件亚秒可达)、断开干净取消 tick、ping 心跳。

TestClient 的 websocket_connect 走内存 ASGI,不起真端口、不碰线上;
HTTP /turns 的同构复用由既有用例回归(行为一字不变)。
"""
from __future__ import annotations

import json
import time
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
    SqliteTurnEventStore,
)


class FakeClaude:
    """ClaudeRunner fake:池恒空闲、闸门恒关(turns 视图的两个探针)。"""

    def is_busy(self, cc_session_id: str) -> bool:
        return False

    def queue_paused(self, cc_session_id: str) -> bool:
        return False


def _auth(sid: int, key: str = "k") -> str:
    return json.dumps({"type": "auth", "key": key, "session": sid})


@pytest.fixture()
def ws_env(tmp_path: Path, monkeypatch):
    """最小 FastAPI app(不 import main)+ 文件内存库;tick 拍缩短到 20ms。"""
    monkeypatch.setattr(routes, "WS_TICK_SEC", 0.02)
    engine = make_engine(f"sqlite:///{tmp_path}/t.db")
    projects = SqliteProjectStore(engine, work_root=tmp_path / "work")
    project = projects.create("wxid_t", "demo")
    sessions = SqliteSessionStore(engine)
    s = sessions.ensure_current(project.id, "事件线")
    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    app.state.projects = projects
    app.state.sessions = sessions
    app.state.ledger = SqliteMessageLedger(engine)
    app.state.turn_events = SqliteTurnEventStore(engine)
    app.state.claude = FakeClaude()
    return TestClient(app, headers={"x-admin-key": "k"}), app.state, s


def test_鉴权失败即拒_先error后close(ws_env):
    """key 不对:发 error 再 close(1008);鉴权不过绝不推任何会话数据。"""
    client, _st, s = ws_env
    with client.websocket_connect("/ws/events") as ws:
        ws.send_text(_auth(s.id, key="bad"))
        assert json.loads(ws.receive_text()) == {"type": "error", "detail": "unauthorized"}
        with pytest.raises(WebSocketDisconnect) as ei:
            ws.receive_text()
        assert ei.value.code == 1008


def test_首条消息不是auth即拒(ws_env):
    """首条消息必须是 auth:别的类型(如抢先发 pong)一律按未鉴权拒。"""
    client, _st, _s = ws_env
    with client.websocket_connect("/ws/events") as ws:
        ws.send_text(json.dumps({"type": "pong"}))
        assert json.loads(ws.receive_text()) == {"type": "error", "detail": "unauthorized"}
        with pytest.raises(WebSocketDisconnect):
            ws.receive_text()


def test_空key仅回环放行_WS同语义(ws_env):
    """未设 admin_key 只认本机回环:TestClient 的 client.host 非回环 → 拒。"""
    client, st, s = ws_env
    st.settings.admin_key = ""
    with client.websocket_connect("/ws/events") as ws:
        ws.send_text(_auth(s.id))
        assert json.loads(ws.receive_text()) == {"type": "error", "detail": "unauthorized"}


def test_会话不存在_error后close(ws_env):
    client, _st, _s = ws_env
    with client.websocket_connect("/ws/events") as ws:
        ws.send_text(_auth(9999))
        assert json.loads(ws.receive_text()) == {"type": "error", "detail": "session not found"}
        with pytest.raises(WebSocketDisconnect) as ei:
            ws.receive_text()
        assert ei.value.code == 1008


def test_鉴权后首拍推全量_与HTTP同构(ws_env):
    """首拍等价首载:消息体 = HTTP /turns 响应原样 + type=turns(前端一套解析)。"""
    client, st, s = ws_env
    st.turn_events.append(s.id, 1, kind="prompt", text="查个东西", payload="{}")
    st.turn_events.append(s.id, 1, kind="text", text="结论:ok", payload="{}")
    with client.websocket_connect("/ws/events") as ws:
        ws.send_text(_auth(s.id))
        msg = json.loads(ws.receive_text())
        assert msg["type"] == "turns"
        http = client.get(f"/api/sessions/{s.id}/turns").json()
        for k in ("fingerprint", "blocks", "oldest_seq", "has_more", "queue_paused"):
            assert msg[k] == http[k], k
        assert msg["blocks"][0]["prompt"] == "查个东西"


def test_新事件亚秒推增量_无变化不推(ws_env):
    """seq 变了才组装推送;静默期没有旧快照混入(混入会顶掉下一条的断言)。"""
    client, st, s = ws_env
    st.turn_events.append(s.id, 1, kind="prompt", text="问", payload="{}")
    with client.websocket_connect("/ws/events") as ws:
        ws.send_text(_auth(s.id))
        first = json.loads(ws.receive_text())
        # 客户端的 pong 等杂音只被消费,不影响推送
        ws.send_text(json.dumps({"type": "pong"}))
        st.turn_events.append(s.id, 1, kind="tool_use", tool="Read", text="a.py")
        second = json.loads(ws.receive_text())
        assert second["fingerprint"] == first["fingerprint"] + 1
        assert second["blocks"][0]["steps"][-1]["tool"] == "Read"
        # 无变化不推:静默跨越多个 tick 后再注入,收到的必须是新指纹
        time.sleep(0.12)
        st.turn_events.append(s.id, 1, kind="text", text="收尾", payload="{}")
        third = json.loads(ws.receive_text())
        assert third["fingerprint"] == second["fingerprint"] + 1


def test_断开干净取消tick(ws_env):
    """客户端断开 → tick 归零:连接生命周期内不泄漏后台任务。"""
    client, st, s = ws_env
    st.turn_events.append(s.id, 1, kind="prompt", text="问", payload="{}")
    before = routes._ws_live_ticks
    with client.websocket_connect("/ws/events") as ws:
        ws.send_text(_auth(s.id))
        assert json.loads(ws.receive_text())["type"] == "turns"
    # with 退出会等 app 协程收尾;留一点余量兜调度抖动
    for _ in range(100):
        if routes._ws_live_ticks == before:
            break
        time.sleep(0.02)
    assert routes._ws_live_ticks == before


def test_ping周期心跳(ws_env, monkeypatch):
    """25s 应用 ping(缩到 60ms 验证机制):turns 之后下一拍就是 ping。"""
    monkeypatch.setattr(routes, "WS_PING_SEC", 0.06)
    client, st, s = ws_env
    st.turn_events.append(s.id, 1, kind="prompt", text="问", payload="{}")
    with client.websocket_connect("/ws/events") as ws:
        ws.send_text(_auth(s.id))
        assert json.loads(ws.receive_text())["type"] == "turns"
        assert json.loads(ws.receive_text()) == {"type": "ping"}


def test_同会话多连接各自独立tick(ws_env):
    """单用户产品不设连接上限:两个连接各自首拍全量、互不干扰。"""
    client, st, s = ws_env
    st.turn_events.append(s.id, 1, kind="prompt", text="问", payload="{}")
    with client.websocket_connect("/ws/events") as w1:
        w1.send_text(_auth(s.id))
        with client.websocket_connect("/ws/events") as w2:
            w2.send_text(_auth(s.id))
            assert json.loads(w2.receive_text())["type"] == "turns"
        assert json.loads(w1.receive_text())["type"] == "turns"
