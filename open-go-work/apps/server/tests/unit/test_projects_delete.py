"""项目删除用例(2026-12-11 升级回收站语义;入口二次确认在调用方):

- 普通项目:会话/事件/流水级联清,本地工作区挪 data/trash(不 rm)
- 远端项目:库行清、转录清理跳过、无本地目录动作(recycled=None)
- 正被通道当 current 的项目(含「默认」)拒 409;current 项目拒 409;忙线拒 409;不存在 404
"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from api.routes import router
from infrastructure.db import make_engine
from infrastructure.db_base import Base
from infrastructure.repositories import (
    SqliteProjectStore,
    SqliteSessionStore,
)
from modules.open_workd.domain.node import NodeOffline


class _Settings:
    admin_key = "k"


class _Runner:
    """假执行器:忙线开关可控,close_session 记账。"""

    def __init__(self) -> None:
        self.busy: set[str] = set()
        self.closed: list[str] = []

    def is_busy(self, cc_session_id: str) -> bool:
        return cc_session_id in self.busy

    async def close_session(self, cc: str) -> None:
        self.closed.append(cc)


def make_env(tmp_path: Path):
    eng = make_engine(f"sqlite:///{tmp_path/'t.db'}")
    Base.metadata.create_all(eng)
    work = tmp_path / "work"
    work.mkdir()
    projects = SqliteProjectStore(eng, work_root=work)
    a = FastAPI()
    a.include_router(router)
    a.state.settings = _Settings()
    a.state.db_engine = eng
    a.state.projects = projects
    a.state.sessions = SqliteSessionStore(eng)
    runner = _Runner()
    a.state.claude = runner
    return a, eng, projects, work, runner


def seed(eng, projects: SqliteProjectStore, work: Path):
    """默认 + 可删项目 p2(带会话/事件/流水);current 恒指默认。"""
    default = projects.ensure_default("wx1")
    p2 = projects.create("wx1", "alpha", slug="alpha")
    (work / "p2").mkdir(exist_ok=True)
    (work / "p2" / "keep.txt").write_text("x")
    with eng.begin() as c:
        c.execute(text(
            "INSERT INTO chat_session (project_id, title, cc_session_id, created_at, updated_at)"
            " VALUES (:p, 's1', 'cc-a', '2026-01-01', '2026-01-01')"), {"p": p2.id})
        sid = c.execute(text("SELECT id FROM chat_session WHERE project_id=:p"),
                        {"p": p2.id}).scalar()
        c.execute(text(
            "INSERT INTO turn_event (session_id, turn_no, seq, kind, tool, text, payload,"
            " trace_id, created_at)"
            " VALUES (:s, 1, 1, 'prompt', '', 'hi', '{}', '', '2026-01-01')"), {"s": sid})
        c.execute(text(
            "INSERT INTO message_record (project_id, sender, sender_name, direction, text,"
            " status, duration_sec, detail, created_at)"
            " VALUES (:p, 'wx1', 'wx1', 'in', 'm', 'ok', 0, '', '2026-01-01')"), {"p": p2.id})
        c.execute(text(
            "INSERT OR REPLACE INTO sender_state (sender, current_project_id, updated_at)"
            " VALUES ('wx1', :p, '2026-01-01')"), {"p": default.id})
    return default, p2


def test_删普通项目_级联清空且工作区挪回收站(tmp_path: Path):
    a, eng, projects, work, runner = make_env(tmp_path)
    _d, p2 = seed(eng, projects, work)
    with TestClient(a, headers={"x-admin-key": "k"}) as client:
        r = client.delete(f"/api/projects/{p2.id}")
        assert r.status_code == 200, r.text
        body = r.json()["deleted"]
        assert body["sessions"] == 1
        assert body["workspace_recycled_to"] and "trash" in body["workspace_recycled_to"]
    with eng.begin() as c:
        assert c.execute(text("SELECT COUNT(*) FROM project")).scalar() == 1  # 只剩默认
        assert c.execute(text("SELECT COUNT(*) FROM chat_session")).scalar() == 0
        assert c.execute(text("SELECT COUNT(*) FROM turn_event")).scalar() == 0
        assert c.execute(text("SELECT COUNT(*) FROM message_record")).scalar() == 0
    assert not (work / "p2").exists()
    assert any((work.parent / "trash").iterdir())
    assert runner.closed == ["cc-a"]  # 池进程收口


class _FakeRegistry:
    """远端删除用的假 registry:在线开关 + RPC 记账。"""

    def __init__(self) -> None:
        self.online = True
        self.calls: list[tuple[int, str, dict]] = []

    def is_online(self, node_id: int) -> bool:
        return self.online

    async def request(self, node_id: int, method: str, params: dict, timeout: float):
        if not self.online:
            raise NodeOffline(f"node {node_id} is offline")
        self.calls.append((node_id, method, params))
        return {"ok": True}


def _with_remote_service(a: FastAPI, online: bool = True):
    from datetime import UTC as _UTC
    from datetime import datetime as _dt

    from modules.open_workd.application.open_workd_service import OpenWorkdService
    from modules.open_workd.infrastructure.open_workd_store import SqliteOpenWorkdStore
    st = SqliteOpenWorkdStore(a.state.db_engine)
    with a.state.db_engine.begin() as c:
        c.execute(text(
            "INSERT OR REPLACE INTO open_workd_node (id, name, public_key, state, created_at,"
            " label, work_dirs_json) VALUES (7, 'n7', 'pk', 'ready', :now, 'remote', NULL)"),
            {"now": _dt.now(_UTC)})
    reg = _FakeRegistry()
    reg.online = online
    a.state.open_workd = OpenWorkdService(st, reg)
    return reg


def test_删远端项目_连根拔远端目录且不动本机转录(tmp_path: Path):
    a, eng, projects, work, _runner = make_env(tmp_path)
    _d, p2 = seed(eng, projects, work)
    with eng.begin() as c:
        c.execute(text("UPDATE project SET node_id=7, cwd='/remote/x' WHERE id=:i"), {"i": p2.id})
    a.state.delete_transcript = lambda sid: pytest.fail("远端项目不得清本机转录")
    reg = _with_remote_service(a)
    with TestClient(a, headers={"x-admin-key": "k"}) as client:
        r = client.delete(f"/api/projects/{p2.id}")
        assert r.status_code == 200, r.text
        body = r.json()["deleted"]
        assert body["workspace_recycled_to"] is None
        assert body["remote_removed"] is True
    # 霸道语义:节点上收到了递归删除,路径=项目 cwd
    assert reg.calls == [(7, "fs.remove", {"path": "/remote/x", "recursive": True})]


def test_删远端项目_节点离线整体拒绝(tmp_path: Path):
    a, eng, projects, work, _runner = make_env(tmp_path)
    _d, p2 = seed(eng, projects, work)
    with eng.begin() as c:
        c.execute(text("UPDATE project SET node_id=7, cwd='/remote/x' WHERE id=:i"), {"i": p2.id})
    _reg = _with_remote_service(a, online=False)
    with TestClient(a, headers={"x-admin-key": "k"}) as client:
        r = client.delete(f"/api/projects/{p2.id}")
        assert r.status_code == 409
        assert "在线" in r.json()["detail"]
    # 库不动(拒绝时无半删态)
    with eng.begin() as c:
        assert c.execute(text("SELECT COUNT(*) FROM project")).scalar() == 2


def test_防呆三连_默认拒_当前项目拒_忙线拒(tmp_path: Path):
    a, eng, projects, work, runner = make_env(tmp_path)
    d, p2 = seed(eng, projects, work)
    p3 = projects.create("wx1", "beta", slug="beta")
    with TestClient(a, headers={"x-admin-key": "k"}) as client:
        # 默认也是普通项目,被通道占用才拒
        assert client.delete(f"/api/projects/{d.id}").status_code == 409
        assert client.delete("/api/projects/9999").status_code == 404
        # p3 设为 current → 拒
        with eng.begin() as c:
            c.execute(text("UPDATE sender_state SET current_project_id=:p"), {"p": p3.id})
        assert client.delete(f"/api/projects/{p3.id}").status_code == 409
        # 忙线 → 拒
        runner.busy.add("cc-a")
        assert client.delete(f"/api/projects/{p2.id}").status_code == 409
