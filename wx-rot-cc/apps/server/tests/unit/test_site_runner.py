"""SystemdSiteRunner:unit 生成、systemctl --user 调用(XDG 回填)、探活原语。

systemd 交互全程 monkeypatch subprocess,只断言命令形态与 unit 文件内容;
端口 bind/HTTP 探活走本机真实 socket(不发外网)。
"""
from __future__ import annotations

import os
import socket
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from domain.site import Site, SiteStartError
from infrastructure import site_runner as sr
from infrastructure.site_runner import SystemdSiteRunner


def _site(**over) -> Site:
    base = dict(
        id=1, project_id=7, name="web", dir="repos/demo", cmd="node index.js",
        port=4701, status="running", created_at="", updated_at="",
        last_probe_at="", probe_ok=None,
    )
    base.update(over)
    return Site(**base)


@pytest.fixture()
def runner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SystemdSiteRunner:
    monkeypatch.chdir(tmp_path)
    return SystemdSiteRunner(unit_dir=tmp_path / "units")


def _patch_proc(monkeypatch: pytest.MonkeyPatch, *, rc: int = 0, out: str = "",
                err: str = "") -> list[dict]:
    calls: list[dict] = []

    def fake_run(cmd, **kwargs):
        calls.append({"cmd": list(cmd), **kwargs})
        return SimpleNamespace(returncode=rc, stdout=out, stderr=err)

    monkeypatch.setattr(sr.subprocess, "run", fake_run)
    return calls


def test_unit文件内容_Restart与append日志行(runner: SystemdSiteRunner, tmp_path: Path):
    cwd = tmp_path / "p7"
    text = runner.render_unit(_site(), cwd=str(cwd))
    assert "[Unit]" in text and "[Service]" in text
    assert "Restart=on-failure" in text  # ADR-013 §2:崩溃自动拉起
    assert f"WorkingDirectory={cwd / 'repos' / 'demo'}" in text  # dir 相对项目根
    assert 'ExecStart=/bin/sh -c "exec node index.js"' in text  # 自由命令经 sh -c
    log = f"StandardOutput=append:{cwd / 'sites' / 'logs' / 'web.log'}"
    assert log in text  # ADR §3.3:stdout/stderr → sites/logs/<name>.log
    assert f"StandardError=append:{cwd / 'sites' / 'logs' / 'web.log'}" in text
    assert "Environment=PORT=4701" in text  # 平台分配端口经 env 交给站点进程


def test_start_写unit并daemon_reload与start(runner: SystemdSiteRunner,
                                            tmp_path: Path,
                                            monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)  # 非交互环境常缺
    calls = _patch_proc(monkeypatch, rc=0)
    runner.start(_site(), cwd=str(tmp_path / "p7"))
    unit = tmp_path / "units" / "wxrot-site-p7-web.service"
    assert unit.is_file()  # unit 落 ~/.config/systemd/user/(测试注入 unit_dir)
    cmds = [c["cmd"] for c in calls]
    assert ["systemctl", "--user", "daemon-reload"] in cmds
    assert ["systemctl", "--user", "start", "wxrot-site-p7-web.service"] in cmds
    env = calls[0]["env"]
    assert env["XDG_RUNTIME_DIR"] == f"/run/user/{os.getuid()}"  # 缺则回填(deploy 同款)


def test_start失败抛SiteStartError带stderr(runner: SystemdSiteRunner,
                                             tmp_path: Path,
                                             monkeypatch: pytest.MonkeyPatch):
    _patch_proc(monkeypatch, rc=1, err="Job failed")
    with pytest.raises(SiteStartError) as ei:
        runner.start(_site(), cwd=str(tmp_path / "p7"))
    assert "Job failed" in str(ei.value)


def test_stop幂等_失败不炸(runner: SystemdSiteRunner, tmp_path: Path,
                            monkeypatch: pytest.MonkeyPatch):
    calls = _patch_proc(monkeypatch, rc=1, err="not loaded")
    runner.stop(_site(), cwd=str(tmp_path / "p7"))  # 停不存在/已停的 unit 不抛
    assert any(c["cmd"][1:3] == ["--user", "stop"] for c in calls)
    assert all(c["cmd"][0].endswith("systemctl") and "--user" in c["cmd"] for c in calls)


def test_is_active按systemctl输出判定(runner: SystemdSiteRunner,
                                        tmp_path: Path,
                                        monkeypatch: pytest.MonkeyPatch):
    _patch_proc(monkeypatch, rc=0, out="active\n")
    assert runner.is_active(_site(), cwd=str(tmp_path / "p7")) is True
    _patch_proc(monkeypatch, rc=3, out="inactive\n")
    assert runner.is_active(_site(), cwd=str(tmp_path / "p7")) is False


def test_port_bindable_真实bind实测(runner: SystemdSiteRunner):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("0.0.0.0", 0))
        occupied = s.getsockname()[1]
        s.listen(1)
        assert runner.port_bindable(occupied) is False  # 被占:仲裁第二查拦下
    s2 = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s2.bind(("0.0.0.0", 0))
    free = s2.getsockname()[1]
    s2.close()
    assert runner.port_bindable(free) is True  # 关闭后可复用(无连接无 TIME_WAIT)


def test_probe_HTTP通_纯TCP回退(runner: SystemdSiteRunner):
    # HTTP 服务:任何状态码(含 404)都算活——dev server 常对 / 回 404
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.listen(1)
        site = _site(port=port)
        import threading

        def _serve():
            conn, _ = s.accept()
            conn.recv(1024)
            conn.sendall(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n")
            conn.close()

        t = threading.Thread(target=_serve, daemon=True)
        t.start()
        assert runner.probe(site, cwd=".") is True
        t.join(timeout=2)
    # 纯 TCP 回退:端口通但不是 HTTP(如裸 tcp 服务)也算活
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port2 = s.getsockname()[1]
        s.listen(1)

        def _accept_once():
            try:
                conn, _ = s.accept()
                conn.close()
            except OSError:
                pass

        t2 = threading.Thread(target=_accept_once, daemon=True)
        t2.start()
        assert runner.probe(_site(port=port2), cwd=".") is True
        t2.join(timeout=2)
    # 无人监听:探活 False
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        dead_port = s.getsockname()[1]
    assert runner.probe(_site(port=dead_port), cwd=".") is False


def test_子进程env_XDG已设则不覆盖(runner: SystemdSiteRunner, tmp_path: Path,
                                     monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/custom-runtime")
    calls = _patch_proc(monkeypatch)
    runner.start(_site(), cwd=str(tmp_path / "p7"))
    assert calls[0]["env"]["XDG_RUNTIME_DIR"] == "/custom-runtime"


def test_真实subprocess模块仍被引用():
    """防呆:实现必须走 subprocess(测试替身按模块属性替换)。"""
    assert sr.subprocess is subprocess
