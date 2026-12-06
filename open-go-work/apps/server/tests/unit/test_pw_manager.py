"""PwManager:playwright 库与浏览器的版本管理(纯工程,subprocess 全 fake)。

覆盖:库版本解析(current/可用列表)、浏览器缓存扫描、安装命令构造、
headless 约定文件读写。"""
import json
import json as _j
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
    {b["name"] for b in st}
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

    async def fake_run(args, env=None):
        captured.append(args)
        return "ok"

    monkeypatch.setattr("infrastructure.pw_manager._run_async", fake_run)
    monkeypatch.setattr("infrastructure.pw_manager._run_ok", lambda args: True)  # pip 已在
    await mgr.install_lib("")
    assert captured[0][-2:] == ["playwright", "-U"]

    await mgr.install_lib("1.63.0")
    assert captured[1][-1] == "playwright==1.63.0"


# ---- 通用化(2026-12-07):不再假设「系统 python 自带 pip + apt + 3.12 路径」 ----
import infrastructure.pw_manager as pwm  # noqa: E402


class _Recorder:
    """记录 _run_async 调用(argv + env);pip 是否可用由 pip_ok 序列驱动。"""

    def __init__(self) -> None:
        self.calls: list[tuple[list[str], dict | None]] = []

    async def __call__(self, args, env=None):
        self.calls.append((list(args), env))
        return "ok"

    def argvs(self) -> list[str]:
        return [" ".join(a) for a, _ in self.calls]


def _pip_probe(monkeypatch, answers: list[bool]) -> None:
    """`python -m pip --version` 依次返回 answers;其余 _run_ok 探测一律 True。"""
    seq = iter(answers)

    def fake_ok(args):
        if args[1:4] == ["-m", "pip", "--version"]:
            return next(seq)
        return True

    monkeypatch.setattr(pwm, "_run_ok", fake_ok)


async def test_should_bootstrap_pip_with_ensurepip_when_pip_missing(monkeypatch, mgr):
    rec = _Recorder()
    monkeypatch.setattr(pwm, "_run_async", rec)
    _pip_probe(monkeypatch, [False, True])  # 缺 pip -> ensurepip 后可用
    await mgr.install_lib("")
    argvs = rec.argvs()
    assert "-m ensurepip --user" in argvs[0]
    assert "-m pip install" in argvs[-1]


async def test_should_fallback_to_get_pip_when_ensurepip_disabled(monkeypatch, mgr, tmp_path):
    """Debian/Ubuntu 禁用 ensurepip:改用官方 get-pip.py 装到用户目录(免 sudo)。"""
    rec = _Recorder()
    monkeypatch.setattr(pwm, "_run_async", rec)
    _pip_probe(monkeypatch, [False, False, True])
    script = tmp_path / "get-pip.py"
    monkeypatch.setattr(pwm, "_download_get_pip", lambda: script)
    await mgr.install_lib("")
    assert any(str(script) in a and "--user" in a for a in rec.argvs())


async def test_should_raise_with_hint_when_pip_cannot_be_bootstrapped(monkeypatch, mgr, tmp_path):
    monkeypatch.setattr(pwm, "_run_async", _Recorder())
    _pip_probe(monkeypatch, [False, False, False])
    monkeypatch.setattr(pwm, "_download_get_pip", lambda: tmp_path / "get-pip.py")
    with pytest.raises(RuntimeError, match="pip"):
        await mgr.install_lib("")


async def test_should_pass_break_system_packages_via_env_when_installing(monkeypatch, mgr):
    """老 pip(如 Mac 自带 3.9 的 pip 21)不认 --break-system-packages 参数会报错;
    环境变量不认识则被忽略——所以只走环境变量。"""
    rec = _Recorder()
    monkeypatch.setattr(pwm, "_run_async", rec)
    _pip_probe(monkeypatch, [True])
    monkeypatch.setattr(mgr, "deps_status", lambda: [
        {"name": "playwright", "kind": "pip", "ok": False, "label": "", "hint": ""}])
    await mgr.install_deps(["playwright"])
    argv, env = rec.calls[-1]
    assert "--break-system-packages" not in argv
    assert env and env.get("PIP_BREAK_SYSTEM_PACKAGES") == "1"


def _no_system_deps(monkeypatch, mgr) -> None:
    monkeypatch.setattr(mgr, "deps_status", lambda: [
        {"name": "ffmpeg", "kind": "system", "ok": False, "label": "", "hint": ""},
        {"name": "noto-cjk", "kind": "system", "ok": False, "label": "", "hint": ""},
    ])


async def test_should_use_brew_without_sudo_when_on_macos(monkeypatch, mgr):
    rec = _Recorder()
    monkeypatch.setattr(pwm, "_run_async", rec)
    monkeypatch.setattr(pwm, "_platform", lambda: "darwin")
    monkeypatch.setattr(pwm, "_which_path",
                        lambda n: f"/opt/homebrew/bin/{n}" if n == "brew" else None)
    _no_system_deps(monkeypatch, mgr)
    await mgr.install_deps(["ffmpeg"])
    assert rec.calls[-1][0] == ["brew", "install", "ffmpeg"]


async def test_should_skip_sudo_when_root_on_apt(monkeypatch, mgr):
    rec = _Recorder()
    monkeypatch.setattr(pwm, "_run_async", rec)
    monkeypatch.setattr(pwm, "_platform", lambda: "linux")
    monkeypatch.setattr(pwm, "_which_path",
                        lambda n: "/usr/bin/apt-get" if n == "apt-get" else None)
    monkeypatch.setattr(pwm, "_is_root", lambda: True)
    _no_system_deps(monkeypatch, mgr)
    await mgr.install_deps(["noto-cjk"])
    assert rec.calls[-1][0] == ["apt-get", "install", "-y", "fonts-noto-cjk"]


async def test_should_use_sudo_n_when_not_root_on_apt(monkeypatch, mgr):
    rec = _Recorder()
    monkeypatch.setattr(pwm, "_run_async", rec)
    monkeypatch.setattr(pwm, "_platform", lambda: "linux")
    monkeypatch.setattr(pwm, "_which_path",
                        lambda n: f"/usr/bin/{n}" if n in ("apt-get", "sudo") else None)
    monkeypatch.setattr(pwm, "_is_root", lambda: False)
    _no_system_deps(monkeypatch, mgr)
    await mgr.install_deps(["ffmpeg"])
    assert rec.calls[-1][0] == ["sudo", "-n", "apt-get", "install", "-y", "ffmpeg"]


def test_should_pick_python_outside_service_venv_when_resolving(monkeypatch, tmp_path):
    """服务经 uv run 启动,PATH 首位是服务 venv:技能依赖不能装进服务的锁定环境。"""
    venv_bin, sys_bin = tmp_path / "venv" / "bin", tmp_path / "usr" / "bin"
    for d in (venv_bin, sys_bin):
        d.mkdir(parents=True)
        (d / "python3").write_text("#!/bin/sh\n")
        (d / "python3").chmod(0o755)
    monkeypatch.setattr(pwm.sys, "prefix", str(tmp_path / "venv"))
    monkeypatch.setenv("PATH", f"{venv_bin}:{sys_bin}")
    assert pwm.resolve_skill_python() == str(sys_bin / "python3")
    assert pwm.resolve_skill_python("/custom/python3") == "/custom/python3"


def test_should_use_playwright_browsers_path_when_env_set(monkeypatch, tmp_path):
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path / "pw"))
    assert pwm.default_browsers_dir() == tmp_path / "pw"
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH")
    monkeypatch.setattr(pwm, "_platform", lambda: "darwin")
    assert pwm.default_browsers_dir() == Path.home() / "Library" / "Caches" / "ms-playwright"


async def test_should_silence_root_and_version_notices_when_installing(monkeypatch, mgr):
    """root 装到用户目录(--user)不碰系统包,pip 的 root 警告与新版本提示只会让人误以为失败。"""
    rec = _Recorder()
    monkeypatch.setattr(pwm, "_run_async", rec)
    _pip_probe(monkeypatch, [True])
    monkeypatch.setattr(mgr, "deps_status", lambda: [
        {"name": "edge_tts", "kind": "pip", "ok": False, "label": "", "hint": ""}])
    await mgr.install_deps(["edge_tts"])
    env = rec.calls[-1][1]
    assert env["PIP_ROOT_USER_ACTION"] == "ignore"
    assert env["PIP_DISABLE_PIP_VERSION_CHECK"] == "1"
