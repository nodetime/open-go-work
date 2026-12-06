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
from infrastructure.site_runner import SystemdSiteRunner
from modules.site.infrastructure import site_runner as sr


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
    unit = tmp_path / "units" / "open-go-work-site-p7-web.service"
    assert unit.is_file()  # unit 落 ~/.config/systemd/user/(测试注入 unit_dir)
    cmds = [c["cmd"] for c in calls]
    assert ["systemctl", "--user", "daemon-reload"] in cmds
    assert ["systemctl", "--user", "start", "open-go-work-site-p7-web.service"] in cmds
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


def test_port_bindable_挥手残留放行_活跃LISTEN照拦(runner: SystemdSiteRunner):
    """暂停→立即恢复实案(2026-11-22):手机 4G 公网 keep-alive 连接,杀进程时
    server 发 FIN 但对端 ACK/FIN 迟迟不到,连接停在 FIN_WAIT_2(分钟级);
    裸 socket 试占撞上 EADDRINUSE,误报「登记外进程占用」(回环复刻不了——
    挥手瞬时完成,这正是当时实验成功、用户真机失败的分叉点)。
    真实服务(node/nginx)listen 都带 SO_REUSEADDR——试占必须同语义:
    挥手残留放行,活跃 LISTEN 照样拦。"""
    # 制造 FIN_WAIT_2:listen → 建连 → 摘 listener → server 侧关,对端不回 FIN
    # 前身 listen 必须带 SO_REUSEADDR(node/nginx 等真实服务默认带)——
    # 残留 socket 的 reuse 位由此继承,放行判定要求两边都有(内核规则)
    lst = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    lst.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    lst.bind(("127.0.0.1", 0))
    fin_port = lst.getsockname()[1]
    lst.listen(1)
    cli = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    cli.connect(("127.0.0.1", fin_port))
    conn, _ = lst.accept()
    lst.close()   # 先摘 listener
    conn.close()  # server 发 FIN;cli 不关 → 停 FIN_WAIT_2(模拟慢 4G)
    try:
        assert runner.port_bindable(fin_port) is True  # 挥手残留不是活人占用
    finally:
        cli.close()
    # 活跃 LISTEN:SO_REUSEADDR 不放行真占用(除非两边 SO_REUSEPORT,平台不做)
    l2 = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    l2.bind(("0.0.0.0", 0))
    listen_port = l2.getsockname()[1]
    l2.listen(1)
    try:
        assert runner.port_bindable(listen_port) is False
    finally:
        l2.close()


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


# ---- 去环境硬绑定(2026-12-07):无 systemd 的机器(容器/未开 systemd 的 WSL)----
def _no_systemctl(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_run(cmd, **kwargs):
        raise FileNotFoundError(2, "No such file or directory", cmd[0])

    monkeypatch.setattr(sr.subprocess, "run", fake_run)


def test_should_raise_site_start_error_with_hint_when_systemctl_missing(
        runner: SystemdSiteRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _no_systemctl(monkeypatch)
    with pytest.raises(SiteStartError) as ei:
        runner.start(_site(), cwd=str(tmp_path / "p7"))
    assert "systemd" in str(ei.value)


def test_should_report_inactive_without_crash_when_systemctl_missing(
        runner: SystemdSiteRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _no_systemctl(monkeypatch)
    runner.stop(_site(), cwd=str(tmp_path / "p7"))
    assert runner.is_active(_site(), cwd=str(tmp_path / "p7")) is False
