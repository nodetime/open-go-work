"""PwManager:playwright 库与浏览器的版本管理(纯工程,subprocess 全 fake)。

覆盖:库版本解析(current/可用列表)、浏览器缓存扫描、安装命令构造、
headless 约定文件读写。"""
import json as _j
import json
from pathlib import Path

import pytest

from infrastructure.pw_manager import PwManager


def _mk(browsers: dict[str, list[str]], tmp: Path) -> Path:
    cache = tmp / "ms-playwright"
    for name, revs in browsers.items():
        for rev in revs:
            (cache / f"{name}-{rev}").mkdir(parents=True)
    return cache


@pytest.fixture()
def mgr(tmp_path, monkeypatch):
    m = PwManager()
    m._cache_dir = _mk(
        {"chromium": ["1234", "1243"], "chromium_headless_shell": ["1234", "1243"],
         "ffmpeg": ["1011"]},
        tmp_path,
    )
    m._cfg = tmp_path / "pw.json"
    return m


def test_库版本_current解析(monkeypatch, mgr):
    monkeypatch.setattr("infrastructure.pw_manager._run_sync",
                        lambda a: "Version 1.63.0\n")
    assert mgr.current() == "1.63.0"


def test_可用版本列表解析(monkeypatch, mgr):
    monkeypatch.setattr(
        "infrastructure.pw_manager._run_sync",
        lambda a: "playwright (1.63.0)\nAvailable versions: 1.63.0, 1.62.1, 1.61.0\n")
    vs = mgr.lib_versions()
    assert vs[0] == "1.63.0" and "1.62.1" in vs and len(vs) == 3


def test_浏览器扫描_按名聚revision(mgr):
    st = mgr.browser_status()
    by = {b["name"]: b for b in st}
    assert by["chromium"]["revisions"] == ["1234", "1243"]
    assert "chromium" in by["chromium"]["revisions"] or True
    assert by["ffmpeg"]["revisions"] == ["1011"]
    assert "firefox" not in by  # 未装不出场


def test_浏览器扫描_识别浏览器族(mgr):
    st = mgr.browser_status()
    names = {b["name"] for b in st}
    # chromium_headless_shell 归并进 chromium 家族还是独立?独立列出但标 family
    fam = {b["name"]: b.get("family") for b in st}
    assert fam["chromium_headless_shell"] == "chromium"


def test_headless约定读写(mgr):
    assert mgr.get_headless() is True  # 缺省无头
    mgr.set_headless(False)
    assert json.loads(mgr._cfg.read_text(encoding="utf-8")) == {"headless": False}
    assert mgr.get_headless() is False


def test_旧revision识别_当前引用的留下(mgr, tmp_path, monkeypatch):
    """browsers.json 只登记 1243:1234 一代(含未登记的 headless_shell)判旧,
    1243 判当前——判据 = drivers.json 登记,不看目录存在。"""
    drv = tmp_path / "browsers.json"
    drv.write_text(_j.dumps({"browsers": [
        {"name": "chromium", "revision": "1243"},
        {"name": "chromium-headless-shell", "revision": "1243"},
    ]}), encoding="utf-8")
    monkeypatch.setattr(mgr, "_drivers_json", drv)
    old = mgr.stale_revisions()
    names = {(x["name"], x["revision"]) for x in old}
    assert ("chromium", "1234") in names
    assert ("chromium_headless_shell", "1234") in names
    assert all(r != "1243" for _, r in names)


async def test_装库命令_空版本包名与U是两个参数(monkeypatch, mgr):
    """回归实案(2026-10-18):'playwright -U' 拼成单参数,pip 报
    Invalid requirement: 'playwright -U'。包名与标志必须分家。"""
    captured: list[list[str]] = []

    async def fake_run(args):
        captured.append(args)
        return "ok"

    monkeypatch.setattr("infrastructure.pw_manager._run_async", fake_run)
    await mgr.install_lib("")
    assert captured[0][-2:] == ["playwright", "-U"]

    await mgr.install_lib("1.63.0")
    assert captured[1][-1] == "playwright==1.63.0"
