"""远端 Claude Code 安装/升级(2026-12-12:节点能力 claude.inspect / claude.upgrade)。

背景:首版由控制面在机器终端里跑 npm,靠命令回显里找结束标记——回显帧先到、
带着标记,被当成「跑完」(三次点击全部假成功)。现改为节点自己做查找与安装,
控制面只发起并跟随任务。本文件锁控制面这一侧:转发、事件流、各失败态的落点。
"""
from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from open_workd_fakes import FakeRegistry
from sqlalchemy import text

import modules.open_workd.application.open_workd_service as svc_module
from config import Settings
from infrastructure.db import make_engine
from infrastructure.db_base import Base
from modules.open_workd import SqliteOpenWorkdStore, open_workd_router
from modules.open_workd.application.open_workd_service import (
    ClaudeUpgradeFailed,
    OpenWorkdService,
)
from modules.open_workd.domain.node import (
    NodeNotFound,
    NodeOffline,
    NodeRevoked,
    RpcRemoteError,
)

ADMIN = {"x-admin-key": "k"}
UP = "claude.upgrade"
INS = "claude.inspect"
BIN = "/root/.open-workd/node/bin/claude"
URL_INFO = "/api/open-workd/machines/7/claude"
URL_UP = "/api/open-workd/machines/7/upgrade-claude"


def job(state: str, **over) -> dict:
    base = {
        "state": state, "started_at_ms": 1, "finished_at_ms": None,
        "lines": [], "lines_total": 0,
        "before_version": "2.1.341", "after_version": None, "changed": False, "error": None,
    }
    base.update(over)
    return base


def info(**over) -> dict:
    base = {
        "found": True, "command": "claude", "bin": BIN, "version": "2.1.341",
        "install_kind": "managed", "prefix": "/root/.open-workd/node", "job": None,
    }
    base.update(over)
    return base


NONE = dict(found=False, bin=None, version=None, install_kind="none", prefix=None)


def make_env(tmp_path: Path, *, online: bool = True):
    engine = make_engine(f"sqlite:///{tmp_path}/t.db")
    Base.metadata.create_all(engine)
    with engine.begin() as c:
        c.execute(text(
            "INSERT INTO open_workd_node (id, name, public_key, state, created_at,"
            " label, work_dirs_json) VALUES (7, 'n7', 'pk', 'ready', :now, 'remote', NULL)"),
            {"now": datetime.now(UTC)})
    registry = FakeRegistry()
    registry.online = online
    service = OpenWorkdService(SqliteOpenWorkdStore(engine), registry)
    app = FastAPI()
    app.include_router(open_workd_router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    app.state.open_workd = service
    return service, registry, app, engine


@pytest.fixture()
def fast_poll(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(svc_module, "CLAUDE_UPGRADE_POLL_SECONDS", 0)


async def collect(agen) -> list[dict]:
    return [event async for event in agen]


def old_node(_p: dict) -> None:
    raise RpcRemoteError(-32601, "method not found")


# ---------------------------------------------------------------- claude_info
async def test_查询_在线且节点支持_原样转述(tmp_path: Path) -> None:
    service, registry, _app, _engine = make_env(tmp_path)
    registry.on(INS, lambda _p: info(version="2.1.346"))
    assert await service.claude_info(7) == info(version="2.1.346")


async def test_查询_离线或老节点_返回None让调用方回落(tmp_path: Path) -> None:
    service, registry, _app, _engine = make_env(tmp_path)
    registry.online = False
    assert await service.claude_info(7) is None
    registry.online = True
    registry.on(INS, old_node)
    assert await service.claude_info(7) is None


# ---------------------------------------------------------------- 升级事件流
async def test_升级_从发起到完成_事件依次为start_log_done(
    tmp_path: Path, fast_poll
) -> None:
    service, registry, _app, _engine = make_env(tmp_path)
    registry.on(UP, lambda _p: info(job=job("running", lines=["$ npm"], lines_total=1)))
    answers = iter([
        info(version="2.1.346", job=job(
            "running", lines=["$ npm", "added 1 package"], lines_total=2)),
        info(version="2.1.346", job=job(
            "done", finished_at_ms=3, lines_total=3,
            lines=["$ npm", "added 1 package", "完成:2.1.341 → 2.1.346"],
            after_version="2.1.346", changed=True)),
    ])
    registry.on(INS, lambda _p: next(answers))
    events = await collect(service.upgrade_claude(7))
    assert [e["type"] for e in events] == ["start", "log", "log", "log", "done"]
    assert events[0] == {
        "type": "start", "before": "2.1.341", "found": True,
        "install_kind": "managed", "bin": BIN,
    }
    assert [e["line"] for e in events[1:4]] == [
        "$ npm", "added 1 package", "完成:2.1.341 → 2.1.346"]
    assert events[-1] == {
        "type": "done", "before": "2.1.341", "after": "2.1.346", "changed": True}
    # 发起一次、跟随两次(没有第二个 npm),完成后复检一次刷新体检里的版本
    assert registry.methods() == [UP, INS, INS, "node.assess"]


async def test_升级_节点上没装_start事件如实带出(tmp_path: Path, fast_poll) -> None:
    service, registry, _app, _engine = make_env(tmp_path)
    registry.on(UP, lambda _p: info(**NONE, job=job("running", before_version=None)))
    registry.on(INS, lambda _p: info(**NONE, job=job(
        "done", before_version=None, after_version="2.1.346", changed=True)))
    events = await collect(service.upgrade_claude(7))
    assert events[0] == {
        "type": "start", "before": None, "found": False,
        "install_kind": "none", "bin": None,
    }
    assert events[-1]["type"] == "done" and events[-1]["after"] == "2.1.346"


async def test_升级_节点报失败_error事件带节点原话(tmp_path: Path, fast_poll) -> None:
    service, registry, _app, _engine = make_env(tmp_path)
    registry.on(UP, lambda _p: info(job=job("running")))
    registry.on(INS, lambda _p: info(job=job(
        "failed", finished_at_ms=9, error="退出码 1:npm ERR! network unreachable")))
    events = await collect(service.upgrade_claude(7))
    assert events[-1] == {
        "type": "error", "message": "退出码 1:npm ERR! network unreachable"}


async def test_升级_节点日志是滚动窗口_按累计行数取增量不重复不漏(
    tmp_path: Path, fast_poll
) -> None:
    service, registry, _app, _engine = make_env(tmp_path)
    registry.on(UP, lambda _p: info(
        job=job("running", lines=["1", "2", "3", "4", "5"], lines_total=5)))
    # 节点裁掉 3 行旧的、添 1 行新的:长度从 5 变 3,靠累计行数(6)才知道「6」是新的
    answers = iter([
        info(job=job("running", lines=["4", "5", "6"], lines_total=6)),
        info(job=job(
            "done", lines=["5", "6", "7"], lines_total=7, after_version="2.1.346")),
    ])
    registry.on(INS, lambda _p: next(answers))
    lines = [e["line"] for e in await collect(service.upgrade_claude(7)) if e["type"] == "log"]
    assert lines == ["1", "2", "3", "4", "5", "6", "7"]


async def test_升级_中途节点重启_报未完成而不是假装成功(
    tmp_path: Path, fast_poll
) -> None:
    service, registry, _app, _engine = make_env(tmp_path)
    registry.on(UP, lambda _p: info(job=job("running")))
    registry.on(INS, lambda _p: info(job=None))
    events = await collect(service.upgrade_claude(7))
    assert events[-1]["type"] == "error" and "重启" in events[-1]["message"]


async def test_升级_老节点不认识方法_提示先升节点(tmp_path: Path) -> None:
    service, registry, _app, _engine = make_env(tmp_path)
    registry.on(UP, old_node)
    with pytest.raises(ClaudeUpgradeFailed, match="版本过旧"):
        await collect(service.upgrade_claude(7))


async def test_升级_前置校验_离线_吊销_不存在(tmp_path: Path) -> None:
    service, registry, _app, engine = make_env(tmp_path, online=False)
    with pytest.raises(NodeOffline):
        await collect(service.upgrade_claude(7))
    registry.online = True
    with engine.begin() as c:
        c.execute(text("UPDATE open_workd_node SET revoked_at=:now WHERE id=7"),
                  {"now": datetime.now(UTC)})
    with pytest.raises(NodeRevoked):
        await collect(service.upgrade_claude(7))
    with pytest.raises(NodeNotFound):
        await collect(service.upgrade_claude(99))


# ---------------------------------------------------------------- API
def test_API_查询_节点实况(tmp_path: Path) -> None:
    _service, registry, app, _engine = make_env(tmp_path)
    registry.on(INS, lambda _p: info(version="2.1.346"))
    with TestClient(app) as client:
        r = client.get(URL_INFO, headers=ADMIN)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["source"] == "node" and body["online"] is True
    assert body["version"] == "2.1.346" and body["install_kind"] == "managed"


def test_API_查询_离线回落_没有体检记录就是none(tmp_path: Path) -> None:
    _service, _registry, app, _engine = make_env(tmp_path, online=False)
    with TestClient(app) as client:
        r = client.get(URL_INFO, headers=ADMIN)
        assert client.get("/api/open-workd/machines/xx/claude", headers=ADMIN).status_code == 404
        assert client.get("/api/open-workd/machines/8/claude", headers=ADMIN).status_code == 404
    assert r.json() == {
        "source": "none", "online": False, "found": None, "command": "", "bin": None,
        "version": None, "install_kind": None, "prefix": None, "job": None,
    }


def test_API_升级_ndjson一行一事件(tmp_path: Path, fast_poll) -> None:
    _service, registry, app, _engine = make_env(tmp_path)
    registry.on(UP, lambda _p: info(job=job("running")))
    registry.on(INS, lambda _p: info(job=job(
        "done", after_version="2.1.346", changed=True)))
    with TestClient(app) as client:
        r = client.post(URL_UP, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("application/x-ndjson")
    events = [json.loads(e) for e in r.text.splitlines() if e]
    assert [e["type"] for e in events] == ["start", "done"]
    assert events[-1]["after"] == "2.1.346"


def test_API_升级_业务态错误走流内error事件(tmp_path: Path) -> None:
    _service, registry, app, _engine = make_env(tmp_path)
    registry.on(UP, old_node)
    with TestClient(app) as client:
        r = client.post(URL_UP, headers=ADMIN)
        missing = client.post("/api/open-workd/machines/99/upgrade-claude", headers=ADMIN)
    assert r.status_code == 200  # 流已开始:错误在流里,不换 HTTP 状态
    assert '"type": "error"' in r.text and "版本过旧" in r.text
    assert missing.status_code == 404


# ---------------------------------------------------------------- 机器页显示的版本
async def test_体检里的版本_三段两段都认(tmp_path: Path) -> None:
    service, _registry, _app, engine = make_env(tmp_path)
    rows = [
        ([{"id": "claude", "level": "soft", "ok": True, "detail": "claude 2.1.341"}], "2.1.341"),
        # 老节点只记到主.次:也给个能看的版本,而不是空白
        ([{"id": "claude", "level": "soft", "ok": True, "detail": "claude 2.1"}], "2.1"),
        ([{"id": "git", "level": "soft", "ok": True, "detail": "git 2.53"}], None),
    ]
    for i, (items, expected) in enumerate(rows):
        with engine.begin() as c:
            c.execute(text(
                "INSERT INTO open_workd_assessment (node_id, checked_at, verdict, items_json)"
                " VALUES (7, :t, 'ready', :items)"),
                {"t": datetime(2026, 12, 12, 10, 0, 0 + i), "items": json.dumps(items)})
        assert service.claude_version(7) == expected, items


async def test_升级完成后_自动复检_机器列表的版本随之更新(tmp_path: Path, fast_poll) -> None:
    service, registry, _app, _engine = make_env(tmp_path)
    registry.on(UP, lambda _p: info(job=job("running")))
    registry.on(INS, lambda _p: info(job=job(
        "done", after_version="2.1.346", changed=True)))
    registry.on("node.assess", lambda _p: {
        "checked_at": "2026-12-12T10:20:35Z", "verdict": "ready",
        "items": [{"id": "claude", "level": "soft", "ok": True, "detail": "claude 2.1.346"}],
    })
    events = await collect(service.upgrade_claude(7))
    assert events[-1]["type"] == "done"
    assert registry.methods()[-1] == "node.assess", "完成前复检一次,刷新体检里的版本"
    assert service.claude_version(7) == "2.1.346"


async def test_升级完成后_复检失败不影响已升级的结论(tmp_path: Path, fast_poll) -> None:
    service, registry, _app, _engine = make_env(tmp_path)
    registry.on(UP, lambda _p: info(job=job("running")))
    registry.on(INS, lambda _p: info(job=job(
        "done", after_version="2.1.346", changed=True)))

    def assess_down(_p: dict) -> None:
        raise RpcRemoteError(-32003, "concurrency full")

    registry.on("node.assess", assess_down)
    events = await collect(service.upgrade_claude(7))
    assert events[-1] == {
        "type": "done", "before": "2.1.341", "after": "2.1.346", "changed": True}


class _FakeCC:
    """服务器自身 CC 版本服务的替身:记调用次数(列表会轮询,必须缓存)。"""

    def __init__(self, version: str) -> None:
        self.version = version
        self.calls = 0

    def status(self) -> dict:
        self.calls += 1
        return {"current": self.version, "latest": "2.1.346", "busy": False, "last": None}


def test_API_机器列表_服务器与节点各带自己的CC版本_服务器值有缓存(tmp_path: Path) -> None:
    _service, _registry, app, engine = make_env(tmp_path)
    cc = _FakeCC("2.1.346")
    app.state.cc_version = cc
    with engine.begin() as c:
        c.execute(text(
            "INSERT INTO open_workd_assessment (node_id, checked_at, verdict, items_json)"
            " VALUES (7, '2026-12-12 10:20:35', 'ready', :items)"),
            {"items": json.dumps([{"id": "claude", "level": "soft", "ok": True,
                                   "detail": "claude 2.1.341"}])})
    with TestClient(app) as client:
        versions = [
            (m["id"], m["claude_version"])
            for m in client.get("/api/open-workd/machines", headers=ADMIN).json()
        ]
        detail = client.get("/api/open-workd/machines/server", headers=ADMIN).json()
    assert versions == [("server", "2.1.346"), ("7", "2.1.341")]
    assert detail["claude_version"] == "2.1.346"
    assert cc.calls == 1, "列表 + 详情共读三次,只起一次 claude --version"
