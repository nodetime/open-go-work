"""ADR-015 终端 WS 端点(/ws/terminal/{project_id}):首条消息鉴权、
replay 重连重放、input/resize 双向、exit 事件。

TestClient 走内存 ASGI(不起真端口);终端用 --norc 快起工厂注入,
生产登录 shell(bash -l 全 env)的冒烟在 test_pty_terminal.py 末尾。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import router
from config import Settings
from infrastructure.db import make_engine
from infrastructure.pty_terminal import PtyTerminal, TerminalManager
from infrastructure.repositories import SqliteProjectStore


def _fast_factory(cwd: str) -> PtyTerminal:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": cwd, "TERM": "dumb", "PS1": "$ ",
    }
    return PtyTerminal(cwd, shell_args=("--norc", "--noprofile", "-i"), env=env)


@pytest.fixture()
def term_env(tmp_path: Path):
    engine = make_engine(f"sqlite:///{tmp_path}/t.db")
    projects = SqliteProjectStore(engine, work_root=tmp_path / "work")
    projects.create("wxid_t", "demo")
    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    app.state.projects = projects
    app.state.terminals = TerminalManager(term_factory=_fast_factory)
    client = TestClient(app, headers={"x-admin-key": "k"})
    yield client, app.state


def _auth(key: str = "k", rows: int = 24, cols: int = 80) -> str:
    return json.dumps({"type": "auth", "key": key, "rows": rows, "cols": cols})


def _drain_until(ws, want_type: str, needle: str = "", timeout: float = 8.0) -> dict:
    """收帧直到 type 匹配且 data 含 needle(超时抛断言)。"""
    import time
    dl = time.monotonic() + timeout
    while True:
        assert time.monotonic() < dl, f"等 {want_type}/{needle} 超时"
        m = ws.receive_json()
        if m.get("type") == want_type and (not needle or needle in m.get("data", "")):
            return m


def test_错key即拒_先error后close(term_env):
    client, _ = term_env
    with client.websocket_connect("/ws/terminal/1") as ws:
        ws.send_text(_auth(key="bad"))
        assert ws.receive_json() == {"type": "error", "detail": "unauthorized"}


def test_项目不存在即拒(term_env):
    client, _ = term_env
    with client.websocket_connect("/ws/terminal/999") as ws:
        ws.send_text(_auth())
        assert ws.receive_json() == {"type": "error", "detail": "project not found"}


def test_端到端_输入命令收输出(term_env):
    client, _ = term_env
    with client.websocket_connect("/ws/terminal/1") as ws:
        ws.send_text(_auth())
        _drain_until(ws, "replay")  # 首帧固定 replay(可空)
        ws.send_text(json.dumps({"type": "input", "data": "echo __WS_OK__\r"}))
        _drain_until(ws, "output", "__WS_OK__")


def test_重连_replay含历史(term_env):
    client, _ = term_env
    with client.websocket_connect("/ws/terminal/1") as ws:
        ws.send_text(_auth())
        _drain_until(ws, "replay")
        ws.send_text(json.dumps({"type": "input", "data": "echo __HIST__\r"}))
        _drain_until(ws, "output", "__HIST__")
    # 第二连接:同一 PTY,历史在缓冲里整段重放
    with client.websocket_connect("/ws/terminal/1") as ws:
        ws.send_text(_auth())
        _drain_until(ws, "replay", "__HIST__")


def test_exit_事件与收口(term_env):
    client, _ = term_env
    with client.websocket_connect("/ws/terminal/1") as ws:
        ws.send_text(_auth())
        _drain_until(ws, "replay")
        ws.send_text(json.dumps({"type": "input", "data": "exit\r"}))
        m = _drain_until(ws, "exit")
        assert m.get("code") == 0



def test_WS鉴权双轨_session_cookie可进_空凭证拒(tmp_path):
    """2026-12-11 用户实报:session 登录后 localStorage 无 key,终端 WS
    单轨(只认首条消息 key)必拒。双轨修复:握手携带 ogw_session cookie
    (superadmin)等价放行;key 与 cookie 都无 → unauthorized。"""
    from infrastructure.db_base import Base
    import infrastructure.repositories  # noqa: F401 -- 注册 Row
    from infrastructure.tenant_store import SqliteTenantStore

    engine = make_engine(f"sqlite:///{tmp_path}/t.db")
    Base.metadata.create_all(engine)
    projects = SqliteProjectStore(engine, work_root=tmp_path / "work")
    projects.create("wxid_t", "demo")
    store = SqliteTenantStore(engine)
    u = store.create_user(username="boss", password="p", superadmin=True)
    token = store.open_session(u.id)
    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    app.state.projects = projects
    app.state.terminals = TerminalManager(term_factory=_fast_factory)
    app.state.tenant_store = store

    # 1) cookie 轨:key 空,靠 ogw_session cookie 进(注意 key 双轨在
    #    admin_key 为空串时仅放行回环——TestClient client.host 是 testclient
    #    字符串,非回环,空 key 必拒 → cookie 是唯一通路,正好测它)
    with TestClient(app, cookies={"ogw_session": token}) as no_ck:
        with no_ck.websocket_connect("/ws/terminal/1") as ws:
            ws.send_text(_auth(key=""))
            m = json.loads(ws.receive_text())
            assert m["type"] == "replay"  # 进来了(cookie 生效)
    # 2) 无 cookie 且 key 空 → unauthorized
    with TestClient(app) as c2:
        with c2.websocket_connect("/ws/terminal/1") as ws:
            ws.send_text(_auth(key=""))
            m = json.loads(ws.receive_text())
            assert m == {"type": "error", "detail": "unauthorized"}
    # 3) cookie 有但非超管 → 拒(不因有 session 就放行)
    plain = store.create_user(username="muggle", password="p2")
    t2 = store.open_session(plain.id)
    with TestClient(app, cookies={"ogw_session": t2}) as c3:
        with c3.websocket_connect("/ws/terminal/1") as ws:
            ws.send_text(_auth(key=""))
            m = json.loads(ws.receive_text())
            assert m == {"type": "error", "detail": "unauthorized"}
    store.close_session(token)
