"""CC 运行时版本管理:npm 探测解析 + 服务状态机(装→验→败则回退)。"""
import json

import pytest

from application.cc_version_service import CCVersionService
from infrastructure.cc_version import CCVersionError, NpmCCVersionManager, valid_version


# ---------------------------------------------------------------- npm 管理器
class _FakeCompleted:
    def __init__(self, stdout: str = "", returncode: int = 0, stderr: str = "") -> None:
        self.stdout, self.stderr = stdout, stderr
        self.returncode = returncode


def _patch_run(monkeypatch, replies: dict, calls: list | None = None):
    def fake_run(argv, *a, **kw):
        if calls is not None:
            calls.append(list(argv))
        for k, v in replies.items():
            if " ".join(argv).startswith(k):
                if isinstance(v, Exception):
                    raise v
                return _FakeCompleted(*v)
        return _FakeCompleted("ok")

    monkeypatch.setattr("infrastructure.cc_version.subprocess.run", fake_run)


def test_当前版本_从version输出解析(monkeypatch):
    _patch_run(monkeypatch, {"claude --version": ("2.1.263 (Claude Code)", 0)})
    assert NpmCCVersionManager().current() == "2.1.263"


def test_当前版本_解析不出则抛(monkeypatch):
    _patch_run(monkeypatch, {"claude --version": ("garbage", 0)})
    with pytest.raises(CCVersionError, match="无法解析"):
        NpmCCVersionManager().current()


def test_命令退出码非零_带stderr抛(monkeypatch):
    _patch_run(monkeypatch, {"npm install": ("", 1, "EACCES permission denied")})
    with pytest.raises(CCVersionError, match="EACCES"):
        NpmCCVersionManager().install("2.1.289")


def test_版本列表_新到旧_滤预发布(monkeypatch):
    vs = json.dumps(["2.1.260", "2.1.263", "2.1.270-beta", "2.1.289"])
    _patch_run(monkeypatch, {"npm view": (vs, 0)})
    assert NpmCCVersionManager().versions() == ["2.1.289", "2.1.263", "2.1.260"]


def test_非法版本号拒装(monkeypatch):
    calls: list = []
    _patch_run(monkeypatch, {}, calls)
    with pytest.raises(CCVersionError, match="非法版本号"):
        NpmCCVersionManager().install("../evil")
    assert calls == []  # 未起进程
    assert valid_version("2.1.289") and not valid_version("2.1.289-beta")


# ---------------------------------------------------------------- 服务状态机
class _FakeMgr:
    """版本管理桩:install 可编程成败,current 跟随最后成功安装的版本。"""

    def __init__(self, start: str = "2.1.263") -> None:
        self.now = start
        self.fail_install: set[str] = set()
        self.installs: list[str] = []

    def current(self) -> str:
        return self.now

    def latest(self) -> str:
        return "2.1.289"

    def versions(self, limit: int = 30) -> list[str]:
        return ["2.1.289", "2.1.263"]

    def install(self, version: str) -> None:
        self.installs.append(version)
        if version in self.fail_install:
            raise CCVersionError(f"npm 装不上 {version}")
        self.now = version


async def test_升级成功_装后即新版本():
    m = _FakeMgr()
    s = CCVersionService(m)
    ok, code, target = s.install("2.1.289")
    assert ok and code == "started" and target == "2.1.289"
    await s._bg[-1]
    assert m.now == "2.1.289" and m.installs == ["2.1.289"]
    assert s.status()["last"]["result"] == "ok"
    assert s.status()["busy"] is False


async def test_升级失败_自动回退到原版本():
    m = _FakeMgr(start="2.1.263")
    m.fail_install.add("2.1.289")
    s = CCVersionService(m)
    s.install("2.1.289")
    await s._bg[-1]
    assert m.installs == ["2.1.289", "2.1.263"]  # 失败后装回原版
    assert m.now == "2.1.263"  # 回到起点
    last = s.status()["last"]
    assert last["result"] == "ok" and last["error"]  # rollback ok + 留失败原因


async def test_回退也失败_标记rollback_failed():
    m = _FakeMgr(start="2.1.263")
    m.fail_install.update({"2.1.289", "2.1.263"})  # 新版旧版都装不上
    s = CCVersionService(m)
    s.install("2.1.289")
    await s._bg[-1]
    last = s.status()["last"]
    assert last["result"] == "failed"
    assert "回退" in last["rollback"]["error"] or last["rollback"]["result"] == "failed"


async def test_并发防抖_忙时拒绝():
    import asyncio
    m = _FakeMgr()
    s = CCVersionService(m)
    s.install(None)  # latest = 2.1.289
    ok2, code, msg = s.install("2.1.288")
    assert ok2 is False and code == "busy" and "进行中" in msg
    await asyncio.sleep(0.05)
    await s._bg[-1]
    assert m.now == "2.1.289"  # 第二次被拒,没有干扰第一次


async def test_指定回退到旧版():
    m = _FakeMgr(start="2.1.289")
    s = CCVersionService(m)
    ok, _code, target = s.install("2.1.263")
    assert ok and target == "2.1.263"
    await s._bg[-1]
    assert m.now == "2.1.263"  # 回退即安装指定版,同一原语
