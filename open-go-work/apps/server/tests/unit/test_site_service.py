"""SiteService 发布编排:配额 → 仲裁两查 → 启动 → 探活 → 双写(ADR-013 §3.2)。

FakeRunner 替身 systemd;port_registry 用真实现(双写语义端到端验)。
"""
from __future__ import annotations

import asyncio
import contextlib
from pathlib import Path
from types import SimpleNamespace
from typing import Protocol

import pytest

from domain.site import (
    Site,
    SiteError,
    SiteNotFound,
    SitePortConflict,
    SiteQuotaExceeded,
    SiteStartError,
    validate_site_name,
)
from infrastructure.db import make_engine
from infrastructure.repositories import SqliteProjectStore
from infrastructure.site_store import SqliteSiteStore
from modules.site.application.site_service import SiteService
from modules.site.infrastructure.port_registry import SqlitePortRegistry


class FakeRunner:
    """SiteRunner 替身:记录启停,端口可占/探活可编。"""

    def __init__(self) -> None:
        self.started: list[str] = []
        self.stopped: list[str] = []
        self.blocked_ports: set[int] = set()
        self.probe_ok = True
        self.start_error: Exception | None = None

    def port_bindable(self, port: int, bind_ip: str = "0.0.0.0") -> bool:
        return port not in self.blocked_ports

    def start(self, site: Site, *, cwd: str) -> None:
        if self.start_error is not None:
            raise self.start_error
        self.started.append(site.name)

    def stop(self, site: Site, *, cwd: str) -> None:
        self.stopped.append(site.name)

    def is_active(self, site: Site, *, cwd: str) -> bool:
        return site.name in self.started

    def probe(self, site: Site, *, cwd: str) -> bool:
        return self.probe_ok


class FakeAlerter:
    def __init__(self, sink: list[str]) -> None:
        self._sink = sink

    async def alert(self, text: str) -> None:
        self._sink.append(text)


class _AlerterProto(Protocol):
    async def alert(self, text: str) -> None: ...


@pytest.fixture()
def env(tmp_path: Path):
    engine = make_engine(f"sqlite:///{tmp_path}/reg.db")
    registry = SqlitePortRegistry(engine)
    projects = SqliteProjectStore(engine, work_root=tmp_path / "work")
    project = projects.create("wxid_t", "demo")
    runner = FakeRunner()
    alerts: list[str] = []
    alerter: _AlerterProto = FakeAlerter(alerts)
    svc = SiteService(
        projects=projects,
        site_stores=SqliteSiteStore.for_project,
        registry=registry,
        runner=runner,
        alerter=alerter,
    )
    return SimpleNamespace(
        svc=svc, projects=projects, registry=registry, runner=runner,
        alerts=alerts, project=project, tmp_path=tmp_path,
    )


def _store(env) -> SqliteSiteStore:
    return SqliteSiteStore.for_project(env.project.cwd)


def test_发布全流程_平台分配端口_running双写(env):
    site = env.svc.publish(env.project.id, "web", "repos/demo", "node index.js")
    assert site.port == 4700  # 段内首个空闲
    assert site.status == "running" and site.probe_ok is True
    assert env.runner.started == ["web"]
    entry = env.registry.lookup(4700)
    assert entry is not None and entry.site_name == "web"
    assert entry.project_id == env.project.id and entry.status == "running"
    row = _store(env).get(env.project.id, "web")
    assert row is not None and row.created_at.endswith("+08:00")
    assert site.last_probe_at.endswith("+08:00")


def test_发布指定端口_与沿用声明端口(env):
    site = env.svc.publish(env.project.id, "web", ".", "node index.js", port=4705)
    assert site.port == 4705

    # CC 自治路径:先直写 site.db 声明(port=4710),再经平台发布不重报端口
    _store(env).upsert(Site(
        id=0, project_id=env.project.id, name="api", dir=".",
        cmd="python -m http.server 4710", port=4710, status="registered",
        created_at="", updated_at="", last_probe_at="", probe_ok=None))
    site2 = env.svc.publish(env.project.id, "api", ".", "python -m http.server 4710")
    assert site2.port == 4710  # 沿用声明端口,不再另分配
    assert env.registry.lookup(4710).site_name == "api"


def test_配额第4个抛SiteQuotaExceeded(env):
    for i in range(3):
        env.svc.publish(env.project.id, f"site{i}", ".", f"cmd{i}")
    with pytest.raises(SiteQuotaExceeded):
        env.svc.publish(env.project.id, "site3", ".", "cmd3")
    assert len(_store(env).list_of(env.project.id)) == 3  # 超额声明不落库


# ------------------------------------------------- 远端项目(2026-12-11 实报)
def test_远端项目_publish拒人话(env):
    """站点进程跑控制面本机 systemd、站点库落本机 cwd:远端项目两样都没有,
    入口直接拒(此前探活轮在本机 mkdir 节点路径炸 PermissionError)。"""
    remote = env.projects.create("wxid_t", "far", node_id=7, cwd="/remote/x")
    with pytest.raises(SiteError, match="远端项目暂不支持站点功能"):
        env.svc.publish(remote.id, "web", ".", "node index.js")
    with pytest.raises(SiteError, match="远端项目暂不支持站点功能"):
        env.svc.list(remote.id)


def test_远端项目_probe_all跳过不炸(env):
    """探活轮遍历全量项目:远端项目的 cwd 是节点路径,本机不存在——
    不得因此 mkdir/炸轮(其余本地项目照常探)。"""
    env.projects.create("wxid_t", "far", node_id=7, cwd="/remote/x")
    env.svc.publish(env.project.id, "web", ".", "node index.js")
    assert env.svc.probe_all() == [(env.project.id, "web", True)]
    assert not Path("/remote/x").exists()  # 本机绝不去建节点路径


def test_端口冲突_occupied_by指向占用者(env):
    env.registry.register(4700, project_id=999, site_name="api")  # 别的项目先占
    with pytest.raises(SitePortConflict) as ei:
        env.svc.publish(env.project.id, "web", ".", "node index.js", port=4700)
    assert "api" in ei.value.occupied_by and "999" in ei.value.occupied_by

    env.runner.blocked_ports = {4711}  # 登记没占、但系统 bind 实测占着(段外程序)
    with pytest.raises(SitePortConflict) as ei2:
        env.svc.publish(env.project.id, "web", ".", "node index.js", port=4711)
    assert "4711" in ei2.value.occupied_by


def test_段外端口与非法名与目录穿越(env):
    with pytest.raises(SiteError):  # 段外端口一律拒(422 族)
        env.svc.publish(env.project.id, "web", ".", "node index.js", port=8080)
    with pytest.raises(SiteError):
        env.svc.publish(env.project.id, "站点一号", ".", "cmd")  # 名字只认英文/数字
    with pytest.raises(SiteError):
        env.svc.publish(env.project.id, "escape", "../outside", "cmd")  # 目录越界
    ok, _ = validate_site_name("web-1")
    assert ok


def test_启动失败_声明保留置failed(env):
    env.runner.start_error = SiteStartError("systemctl start 失败")
    with pytest.raises(SiteStartError):
        env.svc.publish(env.project.id, "web", ".", "node index.js", port=4702)
    row = _store(env).get(env.project.id, "web")
    assert row is not None and row.status == "failed"  # 声明保留
    assert env.registry.lookup(4702) is None  # 端口天然未占登记


def test_启动后探活有重试窗口_慢启动不误杀(env, monkeypatch):
    """systemctl start 返回 ≠ 端口可服务:进程有初始化窗口,单次即探必竞态
    (2026-11-22 demo 实案:Started 同秒被判死回滚)。前两次不通第三次通,须过。"""
    monkeypatch.setattr("modules.site.application.site_service._START_PROBE_WINDOW_SEC", 2.0)
    monkeypatch.setattr("modules.site.application.site_service._START_PROBE_INTERVAL_SEC", 0.05)
    calls = {"n": 0}

    def slow_start_probe(site: Site, *, cwd: str) -> bool:
        calls["n"] += 1
        return calls["n"] >= 3  # 模拟 node/dev server 起来前的窗口期

    env.runner.probe = slow_start_probe
    site = env.svc.publish(env.project.id, "web", ".", "node index.js")
    assert site.status == "running" and site.probe_ok is True
    assert calls["n"] >= 3  # 确实轮询等待过,而非单次

    # resume 同链路:暂停后恢复同样享受窗口
    env.svc.pause(env.project.id, "web")
    calls["n"] = 0
    resumed = env.svc.resume(env.project.id, "web")
    assert resumed.status == "running" and calls["n"] >= 3


def test_启动探活窗口超时_回滚failed并杀进程(env, monkeypatch):
    """窗口内一直不通:抛 SiteStartError、置 failed、回滚杀进程(原语义保留)。"""
    monkeypatch.setattr("modules.site.application.site_service._START_PROBE_WINDOW_SEC", 0.3)
    monkeypatch.setattr("modules.site.application.site_service._START_PROBE_INTERVAL_SEC", 0.05)
    env.runner.probe_ok = False
    with pytest.raises(SiteStartError) as ei:
        env.svc.publish(env.project.id, "web", ".", "node index.js")
    assert "探活不通" in str(ei.value)
    row = _store(env).get(env.project.id, "web")
    assert row is not None and row.status == "failed"
    assert "web" in env.runner.stopped  # 回滚杀进程


def test_暂停恢复_同端口复活(env):
    site = env.svc.publish(env.project.id, "web", ".", "node index.js")
    paused = env.svc.pause(env.project.id, "web")
    assert paused.status == "paused"
    assert env.runner.stopped == ["web"]
    entry = env.registry.lookup(site.port)
    assert entry.status == "paused"  # 端口保留登记(防抢占)

    resumed = env.svc.resume(env.project.id, "web")
    assert resumed.status == "running" and resumed.port == site.port  # 同端口复活
    assert env.registry.lookup(site.port).status == "running"
    assert env.runner.started.count("web") == 2


def test_probe三连败置dead并告警(env):
    env.svc.publish(env.project.id, "web", ".", "node index.js")
    env.runner.probe_ok = False
    for _ in range(3):
        result = env.svc.probe_all()
        assert result == [(env.project.id, "web", False)]
    row = _store(env).get(env.project.id, "web")
    assert row.status == "dead"
    assert env.registry.lookup(4700).status == "dead"
    assert len(env.alerts) == 1  # 告警一次,不重复轰炸
    assert "web" in env.alerts[0] and "demo" in env.alerts[0]

    # dead 不再进探活轮(状态终态,恢复走 resume)
    assert env.svc.probe_all() == []


def test_探活偶败不误杀_恢复即清零(env):
    env.svc.publish(env.project.id, "web", ".", "node index.js")
    env.runner.probe_ok = False
    env.svc.probe_all()
    env.svc.probe_all()
    env.runner.probe_ok = True  # 第三轮自己好了
    assert env.svc.probe_all() == [(env.project.id, "web", True)]
    env.runner.probe_ok = False
    env.svc.probe_all()
    env.svc.probe_all()
    env.runner.probe_ok = False
    env.svc.probe_all()  # 新一轮连败 3 次(计数已清零)→ 现在才判死
    assert _store(env).get(env.project.id, "web").status == "dead"


def test_删除_全链清(env):
    site = env.svc.publish(env.project.id, "web", ".", "node index.js")
    env.svc.delete(env.project.id, "web")
    assert env.runner.stopped == ["web"]
    # 登记行物理删除(2026-12-04 用户拍板双向真删;原 released 留档致
    # 全局站点页删不掉的 bug 根因)
    assert env.registry.lookup(site.port) is None
    assert env.registry.list_all() == []
    assert _store(env).get(env.project.id, "web") is None
    with pytest.raises(SiteNotFound):
        env.svc.delete(env.project.id, "web")


def test_全局删除_级联清项目级站点(env):
    """全局站点页删除 → 停进程 + 删项目声明 + 删登记行(双向同步)。"""
    site = env.svc.publish(env.project.id, "web", ".", "node index.js")
    assert env.svc.registry_delete(site.port) is True
    assert env.runner.stopped == ["web"]
    assert _store(env).get(env.project.id, "web") is None
    assert env.registry.lookup(site.port) is None


def test_全局删除_孤儿行兜底与未知端口(env):
    """项目已删/声明不在的孤儿登记行直接撤行;未知端口 False。"""
    env.registry.register(39099, 999999, "ghost")
    assert env.svc.registry_delete(39099) is True
    assert env.registry.lookup(39099) is None
    assert env.svc.registry_delete(39099) is False


def test_未知项目与未知站点(env):
    with pytest.raises(SiteNotFound):
        env.svc.publish(424242, "web", ".", "cmd")
    env.svc.publish(env.project.id, "web", ".", "node index.js")
    with pytest.raises(SiteNotFound):
        env.svc.pause(env.project.id, "ghost")
    with pytest.raises(SiteNotFound):
        env.svc.resume(env.project.id, "ghost")


def test_手动单点探活(env):
    env.svc.publish(env.project.id, "web", ".", "node index.js")
    ok, site = env.svc.probe_one(env.project.id, "web")
    assert ok is True and site.probe_ok is True
    env.runner.probe_ok = False
    ok2, site2 = env.svc.probe_one(env.project.id, "web")
    assert ok2 is False and site2.probe_ok is False
    assert _store(env).get(env.project.id, "web").status == "running"  # 判死只归定时器
    with pytest.raises(SiteNotFound):
        env.svc.probe_one(env.project.id, "ghost")


async def test_探活定时器幂等(env):
    svc = env.svc
    svc.start_probe_timer()
    t1 = svc._probe_task
    assert t1 is not None
    svc.start_probe_timer()  # 重复调用不叠加
    assert svc._probe_task is t1
    t1.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await t1
