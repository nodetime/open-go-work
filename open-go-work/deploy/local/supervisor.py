"""应用托管策略(策略映射):systemd user unit / 后台进程,./ogw 只认这一个抽象。

- systemd:开机自启(需 linger)、崩溃 3s 自拉、日志进 journal——服务器与开了 systemd 的 WSL
- process:后台进程 + pid 文件——容器、未开 systemd 的 WSL;不随开机自启

systemd 形态与 deploy/update.py、deploy/doctor.py、设置页「重启服务」共用 unit 名 open-go-work
与模板 deploy/systemd/open-go-work.service:无论经 ./ogw 还是 bootstrap 安装,机器形态一致。
"""
from __future__ import annotations

import getpass
import os
import signal
import subprocess
import time
from pathlib import Path
from typing import Protocol

from shell import (
    APP_HOST,
    APP_PORT,
    DEPLOY,
    SERVER,
    STATE,
    find_tool,
    info,
    passed,
    require_tool,
    run,
    warn,
)
from stack_lib import choose_supervisor, render_unit, unit_path_dirs

UNIT_NAME = "open-go-work"
UNIT_TEMPLATE = DEPLOY / "systemd" / f"{UNIT_NAME}.service"
UNIT_FILE = Path.home() / ".config" / "systemd" / "user" / f"{UNIT_NAME}.service"
MODE_FILE = STATE / "supervisor"
LEGACY_MODE = "process"  # 合并前的本地形态:无记录即视为后台进程
_UNIT_TOOLS = ("uv", "node", "claude", "docker", "git")
_STOP_POLL_ROUNDS = 30
_STOP_POLL_SEC = 0.5


class Supervisor(Protocol):
    name: str

    def start(self) -> None: ...  # 安装/刷新并(重)启动,幂等

    def stop(self) -> None: ...

    def running(self) -> bool: ...

    def logs_argv(self) -> list[str]: ...


class ProcessSupervisor:
    name = "process"

    def start(self) -> None:
        if self.running():
            info("应用已在运行,重启以加载最新 .env 与代码")
            self.stop()
        uv = require_tool("uv")
        STATE.mkdir(exist_ok=True)
        log = (STATE / "app.log").open("ab")
        proc = subprocess.Popen(
            [uv, "run", "uvicorn", "--app-dir", "src", "main:app", "--host", APP_HOST,
             "--port", str(APP_PORT), "--log-config", "uvicorn-logcfg.json"],
            cwd=SERVER, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        (STATE / "app.pid").write_text(str(proc.pid))

    def stop(self) -> None:
        stop_pidfile("app")

    def running(self) -> bool:
        return pid_of("app") is not None

    def logs_argv(self) -> list[str]:
        return ["tail", "-n", "200", "-f", str(STATE / "app.log")]


class SystemdSupervisor:
    name = "systemd"

    def start(self) -> None:
        UNIT_FILE.parent.mkdir(parents=True, exist_ok=True)
        UNIT_FILE.write_text(self._render(), encoding="utf-8")
        _systemctl("daemon-reload")
        _systemctl("enable", UNIT_NAME)
        _systemctl("restart", UNIT_NAME)  # 未运行时 restart 即 start
        passed(f"systemd user 服务 {UNIT_NAME} 已安装并启动(开机自启、崩溃自拉)")
        _warn_if_no_linger()

    def stop(self) -> None:
        if UNIT_FILE.exists():
            _systemctl("disable", "--now", UNIT_NAME)

    def running(self) -> bool:
        result = subprocess.run(["systemctl", "--user", "is-active", "--quiet", UNIT_NAME],
                                check=False)
        return result.returncode == 0

    def logs_argv(self) -> list[str]:
        return ["journalctl", "--user", "-u", UNIT_NAME, "-n", "200", "-f"]

    @staticmethod
    def _render() -> str:
        tools = [find_tool(name) for name in _UNIT_TOOLS]
        return render_unit(UNIT_TEMPLATE.read_text(encoding="utf-8"), {
            "SERVER_DIR": str(SERVER),
            "UV_BIN": require_tool("uv"),
            "PATH": os.pathsep.join(unit_path_dirs(tools)),
            "HOST": APP_HOST,
            "PORT": str(APP_PORT),
            "HOME": str(Path.home()),
        })


SUPERVISORS: dict[str, type[ProcessSupervisor] | type[SystemdSupervisor]] = {
    ProcessSupervisor.name: ProcessSupervisor,
    SystemdSupervisor.name: SystemdSupervisor,
}


def systemd_user_available() -> bool:
    try:
        result = subprocess.run(["systemctl", "--user", "show-environment"],
                                capture_output=True, check=False, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def resolve_mode(requested: str) -> str:
    """只判定不动手(setup 用):ConfigError 由调用方转成人话退出。"""
    return choose_supervisor(requested, systemd_available=systemd_user_available())


def current() -> Supervisor:
    """上次 up 选定的托管方式。"""
    mode = MODE_FILE.read_text().strip() if MODE_FILE.exists() else LEGACY_MODE
    return SUPERVISORS.get(mode, ProcessSupervisor)()


def switch_to(mode: str) -> Supervisor:
    """切到本次托管方式:与上次不同且旧形态在跑,先停旧的(防端口冲突),再记录。"""
    previous = current()
    if previous.name != mode and previous.running():
        info(f"托管方式切换:{previous.name} -> {mode},先停旧形态")
        previous.stop()
    STATE.mkdir(exist_ok=True)
    MODE_FILE.write_text(mode)
    return SUPERVISORS[mode]()


# ---- pid 文件(后台进程与 vite 开发服务共用) ----
def pid_of(name: str) -> int | None:
    pid_file = STATE / f"{name}.pid"
    if not pid_file.exists():
        return None
    pid = int(pid_file.read_text().strip() or 0)
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, PermissionError):
        pid_file.unlink(missing_ok=True)
        return None
    return pid


def stop_pidfile(name: str) -> None:
    pid_file = STATE / f"{name}.pid"
    if not pid_file.exists():
        return
    pid = int(pid_file.read_text().strip() or 0)
    try:
        os.killpg(pid, signal.SIGTERM)  # start_new_session:整组收(uv -> uvicorn)
        for _ in range(_STOP_POLL_ROUNDS):
            os.kill(pid, 0)
            time.sleep(_STOP_POLL_SEC)
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    pid_file.unlink(missing_ok=True)
    passed(f"{name} 已停止")


def _systemctl(*args: str) -> None:
    run(["systemctl", "--user", *args])


def _warn_if_no_linger() -> None:
    user = getpass.getuser()
    try:
        result = subprocess.run(["loginctl", "show-user", user, "--property=Linger", "--value"],
                                capture_output=True, text=True, check=False, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return
    if result.returncode == 0 and result.stdout.strip() == "no":
        warn(f"未开 linger:退出登录后服务会停、开机不自启。服务器上执行:sudo loginctl enable-linger {user}")
